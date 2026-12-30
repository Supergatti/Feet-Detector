import time
from accelerator import MODELS
from yolo_foot import FootYOLO, QUICK_CONF, FINE_CONF
import gc
import os
import threading
import numpy as np
import cv2
import accelerator
from accelerator import Session, BASE
from functools import cached_property
import hashlib
from tokenizers import Tokenizer
from PIL import Image

cv2.setNumThreads(3)
WEAR = {
    '裸足': ['bare feet with bare skin and no shoes', 'a barefoot person with naked toes'],
    '露脚鞋': ['feet wearing open toe sandals or flip flops', 'feet wearing slides or strappy heels'],
    '丝袜': ['feet wearing dark sheer patterned fishnet tights', 'feet in black or nude nylon stockings and pantyhose'],
    '袜子': ['feet wearing cotton socks', 'feet covered in fabric socks'],
    '其他鞋': ['sneakers or boots on feet', 'closed shoes worn on feet']
}
VIEWS = {
    '脚底':['the sole of a foot facing the camera', 'underside of a human foot'],
    '脚背':['the top of a foot with toenails', 'looking down at the top of feet'],
    '侧面':['a foot seen from the side, arch and ankle', 'side view of a foot'],
    '后跟':['rear view of a heel and achilles tendon', 'back view of the heels of feet']
}
DETAIL = {
    '脚趾':['visible human toes and toenails','close up of human toes'],
    '后脚跟':['a visible human heel and ankle','close up photo of the heel of a foot'],
    '足弓':['the inner arch of the foot','a visible curved foot arch']
}

def model(name):
    return Session(MODELS/(name+'.onnx'),gpu='quantized' not in name)

def normalize(arr):
    return arr / np.maximum(np.linalg.norm(arr, axis=-1, keepdims=True),1e-8)

def prep(im, mean, std):
    x = (np.asarray(im,dtype=np.float32)/255 - np.float32(mean))/np.float32(std)
    return np.ascontiguousarray(x.transpose(2,0,1)[None])

class Classifier:
    def __init__(self):
        texts = [t for d in (WEAR,VIEWS,DETAIL) for pair in d.values() for t in pair]
        digest=hashlib.sha256(repr(texts).encode()).hexdigest()[:16]
        self.backend='quantized-cpu'
        full_vision=MODELS/'clip_full'/'vision_model.onnx'
        full_text=MODELS/'clip_full'/'text_model.onnx'
        prefer_full=(accelerator.BACKEND!='cpu'
                     and os.getenv('FEET_CLIP_BACKEND','quantized').lower() in ('gpu','full','cuda','1','true')
                     and full_vision.exists() and full_text.exists())
        if prefer_full:
            try:
                cache=BASE/'data'/('clip-text-full-'+digest+'.npy')
                if cache.exists():
                    self.features=np.load(cache,allow_pickle=False)
                else:
                    tokenizer=Tokenizer.from_file(str(MODELS/'tokenizer.json'))
                    tokenizer.enable_padding(pad_id=49407)
                    tokens=tokenizer.encode_batch(['a photo of '+t for t in texts])
                    text_session=Session(full_text,gpu=True)
                    try:
                        out=text_session.run(None,{'input_ids':np.int64([t.ids for t in tokens])})[0]
                    finally:
                        del text_session
                        accelerator.providers.pop('text_model',None)
                        gc.collect()
                    self.features=normalize(normalize(out).reshape(-1,2,512).mean(axis=1))
                    temp=cache.with_suffix('.part.npy')
                    np.save(temp,self.features)
                    temp.replace(cache)
                self.encode=Session(full_vision,gpu=True)
                if accelerator.providers.get(self.encode.name) not in ('CUDA','TensorRT'):
                    # Could not actually get a GPU session (e.g. OOM); fall back
                    # to the original faster-on-CPU quantized model.
                    del self.encode
                    accelerator.providers.pop('vision_model',None)
                    raise RuntimeError('full CLIP is not running on GPU')
                self.backend='full-gpu'
                return
            except Exception:
                gc.collect()
        cached=BASE/'data'/('clip-text-'+digest+'.npy')
        if cached.exists():
            self.features=np.load(cached,allow_pickle=False)
        else:
            tokenizer=Tokenizer.from_file(str(MODELS/'tokenizer.json'))
            tokenizer.enable_padding(pad_id=49407)
            tokens=tokenizer.encode_batch(['a photo of '+t for t in texts])
            out=model('text_model_quantized').run(None,{'input_ids':np.int64([t.ids for t in tokens])})[0]
            self.features=normalize(normalize(out).reshape(-1,2,512).mean(axis=1))
            temp=cached.with_suffix('.part.npy')
            np.save(temp,self.features)
            temp.replace(cached)
        self.encode = model('vision_model_quantized')

    def __call__(self, im, box):
        x,y,X,Y = box
        side = max(X-x,Y-y)
        cx,cy = (x+X)//2,(y+Y)//2
        clips = []
        for s in (.56,.83):
            crop = im.crop((max(0,cx-s*side),max(0,cy-s*side),min(im.width,cx+s*side),min(im.height,cy+s*side)))
            crop = crop.resize((224,224),Image.Resampling.BICUBIC)
            clips.append(prep(crop,[.48145466,.4578275,.40821073],[.26862954,.26130258,.27577711]))
        v = self.encode.run(None,{'pixel_values':np.concatenate(clips)})[0]
        scores = self.features @ normalize(normalize(v).mean(axis=0)) * 100
        w,vs,ds = np.split(scores,[5,9])
        top = w.argsort()[::-1]
        wear = list(WEAR)[top[0]] if w[top[0]]-w[top[1]]>.45 else '不确定'
        view = list(VIEWS)[vs.argmax()] if np.ptp(vs)>1 else '不确定'
        parts = []
        for label,val in zip(VIEWS,vs):
            if val>=vs.max()-.65 and label!='侧面' and view!='不确定':
                parts.append('后脚跟' if label=='后跟' else label)
        for label,val in zip(DETAIL,ds):
            if val>=max(vs.max()-1.3,ds.max()-1.1) and label not in parts:
                parts.append(label)
        if wear in ('其他鞋','袜子'):
            parts = [p for p in parts if p!='脚趾']
        return dict(wear=wear,view=view,parts=parts)

from segmentation import Segmenter, segment_feet

def overlap(a,b):
    x,y,X,Y=a
    u,v,U,V=b
    inter = max(0,min(X,U)-max(x,u))*max(0,min(Y,V)-max(y,v))
    return inter/max(1,min((X-x)*(Y-y),(U-u)*(V-v)))

def box_inside_person(box, persons, margin=0.02):
    """Max fraction of `box` area lying inside any confident person box."""
    if not persons:
        return 1.0
    x, y, X, Y = box
    area = max(1, (X - x) * (Y - y))
    best = 0.0
    for score, (px, py, pX, pY) in persons:
        if score < 0.45:
            continue
        mw = (pX - px) * margin
        mh = (pY - py) * margin
        ix = max(0.0, min(X, pX + mw) - max(x, px - mw))
        iy = max(0.0, min(Y, pY + mh) - max(y, py - mh))
        best = max(best, (ix * iy) / area)
    return best

def candidates(im,poses,det,thorough=False,persons=None):
    found = []
    for kp in poses:
        conf = float(kp[:,2].mean())
        if conf<.50 or kp[0,2]<.40 or kp[3,2]<.40: continue
        a,b,c,h = kp[:,:2]
        tip = (b+c)/2
        vec = tip-h
        length = max(np.linalg.norm(vec),np.linalg.norm(a-h)*1.9)
        if length<12 or length>.85*max(im.size): continue
        points = np.array([a,b,c,h])
        pad = length*.24
        xy = points.min(0)-pad
        end = points.max(0)+pad
        box = np.rint(np.r_[np.maximum(0,xy),np.minimum(im.size,end)]).astype(int).tolist()
        x,y,X,Y=box
        if min(X-x,Y-y)<max(8,.21*length): continue
        if any(overlap(box,item['box'])>.65 for item in found):continue
        cut = min(x,y,im.width-X,im.height-Y)<=0
        visible = ((points[:,0]>=0)&(points[:,0]<im.width)&(points[:,1]>=0)&(points[:,1]<im.height))
        if not any(visible[1:]): continue
        full = bool(visible[1:].all() and min(kp[1:,2])>.36)
        # Foreshortening of the projected toe span suggests a side view.
        side = bool(full and np.linalg.norm(b-c)<.225*np.linalg.norm(vec) and
                    np.linalg.norm(a-h)<.56*np.linalg.norm(vec))
        angle = round(float(np.degrees(np.arctan2(*vec[::-1])))%360) % 360 if full else None
        found.append(dict(box=box,keypoints=kp.tolist(),source='RTMW',score=round(conf,3),partial=cut,angle=angle,side=side,full=full,
                          uncertain=bool(conf<.55 or not full)))
    has_person = bool(persons and any(s >= 0.45 for s, _ in persons))
    if thorough or not found:
        for entry in det(im):
            if isinstance(entry, dict):
                score, box, views = entry['score'], entry['box'], entry.get('views', 1)
            else:
                score, box, views = entry[0], entry[1], 1
            min_score = 0.52 if views >= 2 else FINE_CONF
            if score < min_score or any(overlap(box,item['box'])>.5 for item in found):
                continue
            if has_person and box_inside_person(box, persons) < 0.50:
                if not (views >= 2 and score >= 0.80):
                    continue
            if has_person and views == 1 and score < 0.62:
                continue
            x,y,X,Y = box
            found.append(dict(box=box,source='YOLOv8x',score=score,
                              partial=min(x,y,im.width-X,im.height-Y)==0,
                              angle=None,uncertain=score<(0.62 if views>=2 else 0.72)))
    return found

def sharpness(crop,mask):
    arr = np.asarray(crop)
    h, w = arr.shape[:2]
    if min(h, w) < 32: return None
    if max(h, w) > 1024:
        s = 1024.0 / max(h, w)
        nw, nh = max(32, int(round(w * s))), max(32, int(round(h * s)))
        arr = cv2.resize(arr, (nw, nh), interpolation=cv2.INTER_AREA)
        if mask is not None:
            mask = cv2.resize(mask, (nw, nh), interpolation=cv2.INTER_NEAREST)
    gray = cv2.cvtColor(arr,cv2.COLOR_RGB2GRAY)
    roi = cv2.erode(mask,np.ones((7,7),np.uint8))>0 if mask is not None else np.ones_like(gray,bool)
    if roi.sum()<300: return None
    midtones = gray[roi]
    if np.percentile(midtones,90)<30 or np.std(midtones)<4: return None
    # Compare edge energy at two blur scales, ignoring the mask boundary.
    fine = cv2.GaussianBlur(gray,(0,0),.7)
    coarse = cv2.GaussianBlur(gray,(0,0),2.4)
    def grad(x):
        return cv2.magnitude(cv2.Sobel(x,cv2.CV_32F,1,0),cv2.Sobel(x,cv2.CV_32F,0,1))[roi]
    g = grad(fine)
    cutoff = np.percentile(g,94)
    if cutoff<13: return None
    top = g>=cutoff
    ratio = grad(coarse)[top].mean()/g[top].mean()
    return int(np.clip((1-ratio)*127*min(1.,cutoff/36),0,100))

class Analyzer:
    checkpoint = staticmethod(lambda: None)
    def __init__(self, warm_pose=True, yolo_backend=None):
        self.timings = {}
        self.enrich = False
        self.yolo_backend = yolo_backend
        self._yolo_lock = threading.RLock()
        self._pose_lock = threading.RLock()
        self._segment_lock = threading.RLock()
        if warm_pose:
            _ = self.pose

    @cached_property
    def pose(self):
        from pose import Pose
        # Fast-start mode avoids synchronous TensorRT builds for both pose networks.
        fast = accelerator.BACKEND == 'trt' and os.getenv('FEET_TRT_FAST','1') != '0'
        return Pose(backend='cuda' if fast else None)

    def unload(self, *names):
        """Drop cached models so their GPU arenas can be reclaimed before another stage loads."""
        for name in names:
            self.__dict__.pop(name, None)
        gc.collect()

    @cached_property
    def foot_yolo(self):
        return FootYOLO(backend=self.yolo_backend)

    def detect_feet(self, image, threshold=QUICK_CONF):
        with self._yolo_lock:
            return self.foot_yolo(image, threshold)

    def detect_feet_tta(self, image, threshold=QUICK_CONF, flip=True, lower=True):
        with self._yolo_lock:
            return self.foot_yolo.detect_tta(image, threshold, flip=flip, lower=lower)

    @cached_property
    def segment(self):
        return Segmenter()

    @cached_property
    def classify(self):
        return Classifier()

    def locate(self,im,thorough=False):
        self.checkpoint()
        start = time.monotonic()
        with self._pose_lock:
            poses, persons = self.pose.detect(im, self.checkpoint)
        self.checkpoint()
        result = candidates(im,poses,lambda image:self.detect_feet_tta(image,0.52),thorough,persons=persons)
        self.timings = dict(detect=round((time.monotonic()-start)*1000))
        self.checkpoint()
        return result

    def analyze_path(self,path,output,reader,fine=False):
        # Most camera JPEGs can be decoded at reduced resolution by libjpeg.
        # Use native pixels for all mask and focus measurements on positive hits.
        with Image.open(path) as src:
            if src.format in ('JPEG','MPO') and min(src.size)>=2200:
                src.draft('RGB',(1000,1000))
                from PIL import ImageOps
                preview=ImageOps.exif_transpose(src).convert('RGB')
            else:
                preview=None
        if preview is None and not fine:
            return self.analyze(reader(path)[0],output)
        native = reader(path)[0] if preview is None else None
        source = native if preview is None else preview
        # Fine mode checks YOLO even if the pose estimator already found one foot.
        found=self.locate(source,thorough=fine)
        self.checkpoint()
        if not found:
            return dict(status='未检出',feet=[],pixels=0,percent=0,segmented=True,
                        fine_only=fine)
        decode_start = time.monotonic()
        im = native if native is not None else reader(path)[0]
        if native is None:
            self.timings['decode'] = round((time.monotonic()-decode_start)*1000)
        sx,sy=im.width/source.width,im.height/source.height
        for entry in found:
            if entry.get('keypoints'):
                entry['keypoints']=[[x*sx,y*sy,c] for x,y,c in entry['keypoints']]
            entry['box']=[round(pos*scale) for pos,scale in zip(entry['box'],(sx,sy,sx,sy))]
        if not fine:
            return self.analyze(im,output,found)
        for f in found:
            f.update(parts=[],wear='待评价',view='待评价')
        self.checkpoint()
        start=time.monotonic()
        with self._segment_lock:
            segmenter=self.segment
        self.timings['load']=round((time.monotonic()-start)*1000)
        start=time.monotonic()
        result=segment_feet(segmenter,im,found,output,self.checkpoint,self.timings)
        self.timings['segment']=round((time.monotonic()-start)*1000)
        result['fine_only']=True
        return result

    def analyze(self,im,output,found=None):
        if found is None: found=self.locate(im)
        if not found:
            return dict(status='未检出',feet=[],pixels=0,percent=0)
        self.checkpoint()
        started = time.monotonic()
        with self._segment_lock:
            segmenter = self.segment
        loaded = time.monotonic()
        self.timings['load'] = round((loaded-started)*1000)
        started = loaded
        result = segment_feet(segmenter, im, found, output, self.checkpoint, self.timings)
        self.timings = dict(getattr(self,'timings',{}),segment=round((time.monotonic()-started)*1000))
        classify_started=time.monotonic()
        for foot in found:
            self.checkpoint()
            foot.update(self.classify(im, foot['box']))
            if foot.get('side'):
                foot['view'] = '侧面'
                foot['parts'] = [p for p in foot['parts'] if p not in ('脚底','脚背')]
            if foot.get('full') is False or (foot['uncertain'] and foot['source'] in ('DETR','YOLOv8x')):
                foot.update(parts=[],view='不确定')
            if foot['sharp'] is None or (foot['uncertain'] and foot['source'] in ('DETR','YOLOv8x')):
                foot['wear']='不确定'
        if self.enrich:
            from studio_scoring import apply_surface_metrics
            result.update(apply_surface_metrics(im, found, None))
        self.timings['classify'] = round((time.monotonic()-classify_started)*1000)
        return result
