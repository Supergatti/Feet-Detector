"""Local performance diagnostics. No inference unless --image is supplied."""
import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import shutil
import subprocess
import threading
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

BASE = Path(__file__).resolve().parent


def sample(report, name, run, count=1):
    times = []
    for _ in range(count):
        start = perf_counter()
        value = run()
        times.append(round((perf_counter()-start)*1000, 2))
    report[name] = dict(ms=times, median_ms=round(median(times),2))
    print(name, report[name], flush=True)
    return value


def masks(report, count):
    import numpy as np
    from PIL import Image
    from segmentation import PackedUnion

    def encode(size, boxes, packed):
        stream = BytesIO()
        if packed:
            union = PackedUnion(size)
            for box, mask in boxes:
                union.add(box, mask, int(np.count_nonzero(mask)))
            union.save(stream)
            area = union.area
        else:
            union = np.zeros(size[::-1],np.uint8)
            for (x,y,X,Y), mask in boxes:
                union[y:Y,x:X] |= mask
            area = int(union.sum())
            Image.fromarray(union*255).convert('1').save(stream,format='PNG')
        return stream.getvalue(),area

    for w,h in [(3712,5568),(73,39)]:
        boxes = []
        for box in [(w//3+1,h//4,w-7,h-5),(5,h//3,w,h)]:
            x,y,X,Y=box
            mask = np.ones((Y-y,X-x),np.uint8)
            mask[::17,::3] = 0
            boxes.append((box,mask))
        outputs = []
        for packed,label in [(False,'reference'),(True,'packed')]:
            key = f'mask_{w}x{h}_{label}'
            data,area = sample(report,key,lambda:encode((w,h),boxes,packed),count)
            report[key].update(bytes=len(data),area=area)
            with Image.open(BytesIO(data)) as image:
                outputs.append((image.size,image.mode,image.tobytes(),area))
        if outputs[0] != outputs[1]:
            raise ValueError('蒙版像素或面积不一致')


def gallery(report, tmp, count):
    source = BASE/'data'/'test-library.db'
    snapshot = tmp/'snapshot.db'
    if source.exists():
        src = sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)
        dst = sqlite3.connect(snapshot)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
    os.environ.update(FEET_DATABASE=str(snapshot),FEET_PRELOAD='0',FEET_LAN='0')
    import studio_server as studio
    core = studio.core
    core.CACHE = tmp
    client = core.app.test_client()
    for route in ('list','studio-list'):
        def request_list(query=''):
            response = client.get('/api/'+route+query)
            if response.status_code!=200:
                raise RuntimeError(f'{route}: HTTP {response.status_code}')
            return response
        response = sample(report,route,request_list,count)
        payload = response.get_json()
        report[route].update(items=len(payload['items']),bytes=len(response.data))
        query = f"?instance={payload['instance']}&since={payload['revision']}"
        sample(report,route+'_unchanged',lambda:request_list(query),count)
        if payload['items']:
            core.publish(payload['items'][0]['id'])
            delta = sample(report,route+'_one',lambda:request_list(query),count)
            report[route+'_one']['items'] = len(delta.get_json()['items'])
        del response,payload
    return studio


class MemorySampler:
    """Approximate peaks only. WDDM can report process usage as N/A."""
    def __init__(self, report):
        self.data = report['gpu_mib'] = {}
        self.phase = 'idle'
        self.stop = threading.Event()
        self.exe = shutil.which('nvidia-smi')
        self.thread = threading.Thread(target=self._sample,daemon=True)

    def _query(self, query):
        result = subprocess.run([self.exe,'-i','0',query,'--format=csv,noheader,nounits'],
                                capture_output=True, text=True, timeout=3, check=True,
                                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return result.stdout.strip()

    def _sample(self):
        while not self.stop.is_set():
            phase = self.phase
            try:
                used = int(self._query('--query-gpu=memory.used'))
                entry = self.data.setdefault(phase,dict(samples=0,device_peak=0,process_peak=None))
                entry['samples'] += 1
                entry['device_peak'] = max(entry['device_peak'],used)
                try:
                    rows = self._query('--query-compute-apps=pid,used_gpu_memory')
                except subprocess.SubprocessError:
                    rows = ''
                current = None
                for line in rows.splitlines():
                    pid,_,value = line.partition(',')
                    if pid.strip()==str(os.getpid()) and value.strip().isdigit():
                        current = int(value)
                if current is not None:
                    entry['process_peak'] = max(entry['process_peak'] or 0,current)
            except (OSError,subprocess.SubprocessError,ValueError) as exc:
                self.data['unavailable'] = type(exc).__name__
                return
            self.stop.wait(.4)

    def __enter__(self):
        if self.exe:
            self.thread.start()
        else:
            self.data['unavailable']='nvidia-smi'
        return self

    def __exit__(self,*args):
        self.stop.set()
        if self.exe:
            self.thread.join()


def inference(report, studio, tmp, image, count, sampler, save):
    sampler.phase = 'detection'
    pipeline = studio.pipeline
    core = studio.core
    model = sample(report,'init_detect',pipeline._prepare_detect)
    token = 'profile'
    def detect():
        core.state['timings'] = {}
        return pipeline.detect_and_segment(model,image,None,None,token)
    sample(report,'first_detect',detect)
    result = sample(report,'warm_detect',detect,count)
    report['warm_detect'].update(timings=core.state['timings'].copy(),feet=len(result['feet']),pixels=result['pixels'])
    report['detect_engine'] = core.engine_state()['providers']
    if not result['feet']:
        return
    if result['pixels']:
        (tmp/'profile.new.png').replace(tmp/'profile.png')
    # Rotate sessions exactly as the Studio worker does on a 4 GiB GPU.
    save()
    sampler.phase = 'evaluation'
    classifier = sample(report,'init_evaluate',pipeline._prepare_evaluate)
    def evaluate():
        return pipeline._classify_and_score(classifier,image,token,result)
    sample(report,'first_evaluate',evaluate)
    sample(report,'warm_evaluate',evaluate,count)
    report['evaluate_engine'] = core.engine_state()['providers']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image',type=Path,help='可选，指定一张本地照片才运行模型')
    parser.add_argument('--repeat',type=int,default=2,choices=range(1,11))
    args = parser.parse_args()
    if args.image and (not args.image.is_file() or args.image.suffix.lower() not in ('.jpg','.jpeg','.png')):
        parser.error('请指定已有的 JPG 或 PNG 文件')
    sys.path.insert(0,str(BASE/'local_lib'))
    out = BASE/'data'/'benchmark'/'profile.json'
    out.parent.mkdir(exist_ok=True,parents=True)
    report = {}
    def save():
        staging = out.with_suffix('.json.tmp')
        staging.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
        staging.replace(out)
    with TemporaryDirectory() as folder:
        tmp = Path(folder)
        try:
            masks(report,args.repeat)
            save()
            studio = gallery(report,tmp,args.repeat)
            save()
            if args.image:
                with MemorySampler(report) as sampler:
                    inference(report,studio,tmp,args.image.resolve(),args.repeat,sampler,save)
        finally:
            save()
            print(out)


if __name__ == '__main__':
    main()
