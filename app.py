import choose_folder
import networking
from gallery_jobs import QUICK_VERSION
import gc
import gzip
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from flask import Flask, request, send_file, abort, jsonify
from PIL import Image, ImageOps

BASE = Path(__file__).resolve().parent
ROOT = Path(os.getenv("FEET_LIBRARY", r"E:\Test")).resolve()
CACHE = BASE/'data'/'test-cache'
DB = Path(os.getenv('FEET_DATABASE') or BASE/'data'/'test-library.db')
CACHE.mkdir(exist_ok=True,parents=True)
VERSION = '2.1'
app = Flask(__name__,static_folder='ui',static_url_path='/ui')
app.config['MAX_CONTENT_LENGTH'] = 4096
app.json.ensure_ascii = False
app.json.sort_keys = False
lock = threading.RLock()
picker = threading.Lock()
worker = None
pause = threading.Event()
stop = threading.Event()
state = dict(scope='scan',running=False,paused=False,phase='就绪',done=0,total=0,errors=[])
analyzer = None

@contextmanager
def db():
    c = sqlite3.connect(DB, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()

with db() as c:
    c.execute('pragma journal_mode=wal')
    c.execute('''CREATE TABLE IF NOT EXISTS images(
        id INTEGER PRIMARY KEY,path TEXT UNIQUE,stamp TEXT,token TEXT,digest TEXT,
        w INTEGER,h INTEGER,bytes INTEGER,exif TEXT,analysis TEXT,version TEXT,
        rating INTEGER DEFAULT 0, fav INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0,
        active INTEGER DEFAULT 1)''')

    c.execute('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
    c.execute('''CREATE TABLE IF NOT EXISTS quick_boxes (
        image_id INTEGER PRIMARY KEY, token TEXT NOT NULL, version TEXT NOT NULL, result TEXT NOT NULL)''')
    saved = c.execute("SELECT value FROM settings WHERE key='library'").fetchone()
    if saved and not os.getenv('FEET_LIBRARY'):
        ROOT = Path(saved[0])

# Import and inference run independently. A global job follows the same import
# stream from its beginning, even when the user starts it mid-import.
importing = dict(running=False,phase='就绪',done=0,errors=[])
import_worker = None
import_stop = threading.Event()
ready = []
stream = threading.Condition()
model_lock = threading.Lock()
revision_lock = threading.Lock()
result_ready = threading.Condition(revision_lock)
live_slots = threading.BoundedSemaphore(2)
revision = 0
history = []
instance = os.urandom(8).hex()
backend = os.getenv('FEET_BACKEND','cpu').lower()
if backend not in ('trt','cuda','cpu'): backend='cpu'
engine = dict(status='等待加载',mode=backend)
warming = False
warm_ms = None
warm_errors = []
upgrading = False
upgrade_ms = None
upgrade_error = None
_upgrade_thread = None
_upgrade_generation = 0
_upgrade_guard = threading.Lock()
downloading_models = False
download_status = ''
download_error = None
_download_guard = threading.Lock()
with db() as c:
    saved_engine=c.execute("SELECT value FROM settings WHERE key='engine'").fetchone()
    if saved_engine and saved_engine[0] in ('cpu','cuda','trt') and 'FEET_BACKEND' not in os.environ:
        engine['mode']=saved_engine[0]


def publish(row_id=None):
    global revision
    with revision_lock:
        revision += 1
        result_ready.notify_all()
        if row_id is None:
            history.clear()
        history.append((revision,row_id))
        if len(history)>4096:
            del history[:1024]


PRELOAD_LABELS = {
    'pose': '准备姿态识别',
    'foot_yolo': '准备核心识别引擎',
    'segment': '准备精细轮廓引擎',
    'classify': '准备智能评分引擎',
}


@contextmanager
def engine_step(label, background=False):
    field = 'upgrade_phase' if background else 'status'
    engine[field] = label
    started = time.monotonic()
    try:
        yield
    finally:
        ms = round((time.monotonic()-started)*1000)
        # Publish a new mapping so HTTP readers never see an in-place mutation.
        with _upgrade_guard:
            engine['steps'] = {**engine.get('steps', {}), label:ms}
        print(f'[engine] {label} · {ms} ms', flush=True)


def record_cache(before, detector):
    import accelerator
    from yolo_foot import MODEL_PATH
    after = accelerator.engine_snapshot(MODEL_PATH)
    if detector.net.provider != 'TensorRT':
        result = f'TensorRT 不可用，已使用 {detector.net.provider}'
    elif not after:
        result = '未发现已保存的引擎'
    elif before == after:
        result = '已有引擎，缓存文件未改写'
    else:
        result = '引擎缓存已更新' if before else '已生成引擎缓存'
    engine['cache_status'] = result
    print(f'[engine] YOLO · {result}', flush=True)


def _get_analyzer_locked():
    global analyzer
    if analyzer is None:
        engine.update(status='初始化识别引擎')
        try:
            with engine_step('初始化识别引擎'):
                import accelerator
                accelerator.BACKEND='cpu' if _fast_trt_enabled() else engine['mode']
                from vision import Analyzer
                model=Analyzer(warm_pose=False)
            model.enrich=app.config.get('STUDIO_METRICS',False)
            analyzer=model
        except Exception:
            engine.update(status='加载失败')
            raise
    return analyzer


def _load_models_locked(model,names):
    """Materialize cached models while model_lock is held.

    When TensorRT is selected, load lightweight CPU sessions first (~0.5s, 0 VRAM)
    so the user can browse and detect immediately while TensorRT compiles in the
    background with full free VRAM.
    """
    try:
        for name in names:
            if name in vars(model):
                continue
            label = PRELOAD_LABELS.get(name,'加载模型')
            if name == 'foot_yolo':
                import accelerator
                from yolo_foot import MODEL_PATH
                backend = engine['mode']
                before = {}
                if backend == 'trt':
                    with engine_step('检查极速引擎缓存'):
                        before = accelerator.engine_snapshot(MODEL_PATH)
                    if _fast_trt_enabled():
                        backend = 'cpu'
                        engine['cache_status'] = '正在后台准备极速引擎，当前已由 CPU 先行接管识别'
                        label = '正在启用 CPU 先行识别'
                    elif before:
                        label = '加载极速引擎缓存'
                    else:
                        label = '正在编译极速引擎'
                if backend != 'trt' and engine['mode'] != 'trt':
                    label = '正在启用显卡加速' if backend == 'cuda' else '正在准备标准模式'
                model.yolo_backend = backend
            with engine_step(label):
                loaded = getattr(model,name)
            if name in ('foot_yolo','pose'):
                try:
                    with engine_step('预热核心引擎' if name=='foot_yolo' else '预热姿态引擎'):
                        loaded.warmup()
                except Exception:
                    model.__dict__.pop(name,None)
                    raise
                if name == 'foot_yolo' and backend == 'trt':
                    record_cache(before,loaded)
    except Exception:
        engine.update(status='加载失败')
        raise
    return model


def preload_names():
    # Leave segmentation and classification lazy.
    if os.getenv('FEET_PRELOAD_POSE','1')!='0':
        return ('foot_yolo','pose')
    return ('foot_yolo',)


def ensure_models(names):
    """Load the named models now, before the first image of a task."""
    with model_lock:
        model=_get_analyzer_locked()
        _load_models_locked(model,names)
        engine.update(status='就绪')
    if 'foot_yolo' in names and _fast_trt_enabled() and model.yolo_backend in ('cpu','cuda'):
        _start_trt_upgrade(model)
    return model


def get_analyzer():
    with model_lock:
        fresh=analyzer is None
        model=_get_analyzer_locked()
        if fresh:
            engine.update(status='就绪')
        return model


def _fast_trt_enabled():
    return engine['mode']=='trt' and os.getenv('FEET_TRT_FAST','1')!='0'


def _start_trt_upgrade(model):
    """Compile/load TensorRT YOLO in the background while CPU keeps serving photos."""
    global upgrading,upgrade_ms,upgrade_error,_upgrade_thread,_upgrade_generation
    with _upgrade_guard:
        if upgrading or analyzer is not model or model.yolo_backend not in ('cpu','cuda'):
            return False
        # One attempt per resident model, including insufficient VRAM.
        serve_backend = model.yolo_backend
        model.yolo_backend = None
        upgrading=True
        engine['upgrade_phase']='正在后台准备极速引擎（当前已用 CPU 流畅识别）'
        upgrade_ms=None
        upgrade_error=None
        _upgrade_generation+=1
        generation=_upgrade_generation
        thread=threading.Thread(target=_upgrade_to_trt,args=(model,generation,serve_backend),
                                daemon=True,name='trt-upgrade')
        _upgrade_thread=thread
        thread.start()
    return True


def _upgrade_to_trt(model,generation,serve_backend='cpu'):
    global upgrading,upgrade_ms,upgrade_error
    started=time.monotonic()
    candidate=None
    try:
        import accelerator
        from yolo_foot import FootYOLO
        from yolo_foot import MODEL_PATH
        with engine_step('检查可用显存（CPU 正常运行中）', background=True):
            free=accelerator.free_vram()
        default_min = '1200' if serve_backend == 'cpu' else '2200'
        minimum=int(os.getenv('FEET_TRT_MIN_FREE_MIB',default_min))
        if free is None or free < minimum*1024**2:
            available='未知' if free is None else f'{round(free/1024**2)} MiB'
            raise RuntimeError(f'可用显存不足（{available}，至少需要 {minimum} MiB），已保持当前流畅模式')
        before=accelerator.engine_snapshot(MODEL_PATH)
        phase='正在后台加载极速引擎缓存（CPU 正常运行中）' if before else '正在后台编译极速引擎（约 1–2 分钟，当前可正常用 CPU 识别）'
        with engine_step(phase, background=True):
            candidate=FootYOLO(backend='trt',register=False)
        if candidate.net.provider!='TensorRT':
            raise RuntimeError('当前环境暂不支持极速引擎，已保持流畅模式')
        with engine_step('正在完成极速引擎预热（CPU 正常运行中）', background=True):
            candidate.warmup()
        if candidate.net.provider!='TensorRT':
            raise RuntimeError('极速引擎预热未完成，已保持流畅模式')
        record_cache(before,candidate)
        with engine_step('正在无感切换至极速引擎', background=True), model._yolo_lock:
            if (generation!=_upgrade_generation or engine['mode']!='trt'
                    or analyzer is not model or not upgrading):
                raise RuntimeError('模式已切换，取消本次更新')
            candidate.net.register=True
            old=model.foot_yolo
            model.__dict__['foot_yolo']=candidate
            accelerator.BACKEND='trt'
            accelerator.providers[candidate.net.name]=candidate.net.provider
            if candidate.net.warning:
                accelerator.warnings[candidate.net.name]=candidate.net.warning
            else:
                accelerator.warnings.pop(candidate.net.name,None)
        del old
        # Upgrade pose models loaded during the temporary CPU phase to CUDA GPU.
        old_pose = model.__dict__.get('pose')
        if old_pose is not None and (
            old_pose.yolo.provider not in ('CUDA','TensorRT')
            or old_pose.rtm.provider not in ('CUDA','TensorRT')
        ):
            from pose import Pose
            with engine_step('正在将姿态识别切换至显卡（CUDA）', background=True):
                new_pose = Pose(backend='cuda', register=False)
                new_pose.warmup()
            with model._pose_lock:
                if (generation==_upgrade_generation and engine['mode']=='trt'
                        and analyzer is model and upgrading):
                    new_pose.yolo.register = True
                    new_pose.rtm.register = True
                    old_pose = model.__dict__.get('pose')
                    model.__dict__['pose'] = new_pose
                    for net in (new_pose.yolo, new_pose.rtm):
                        accelerator.providers[net.name] = net.provider
                        if net.warning:
                            accelerator.warnings[net.name] = net.warning
                        else:
                            accelerator.warnings.pop(net.name, None)
            del old_pose
        # Drop any CPU-loaded segmenter from the temporary CPU phase so the next
        # segmentation loads cleanly on CUDA GPU.
        with model._segment_lock:
            old_seg = model.__dict__.get('segment')
            if old_seg is not None and (
                old_seg.encode.provider not in ('CUDA','TensorRT')
                or old_seg.decode.provider not in ('CUDA','TensorRT')
                or old_seg.encode.name == 'vision_encoder_quantized'
            ):
                model.__dict__.pop('segment', None)
                for seg_key in ('vision_encoder_quantized', 'prompt_encoder_mask_decoder'):
                    if accelerator.providers.get(seg_key) == 'CPU':
                        accelerator.providers.pop(seg_key, None)
                del old_seg
        print(f'[trt] YOLO 后台加载完成 · {round((time.monotonic()-started)*1000)} ms',flush=True)
    except Exception as exc:
        upgrade_error=f'{type(exc).__name__}: {exc}'
        print(f'[trt] 后台加载跳过 · {upgrade_error}',flush=True)
    finally:
        candidate=None
        gc.collect()
        upgrade_ms=round((time.monotonic()-started)*1000)
        with _upgrade_guard:
            engine['upgrade_phase']=''
            upgrading=False


def warm():
    global warming,warm_ms,warm_errors
    started=time.monotonic()
    errors=[]
    try:
        ensure_models(preload_names())
    except Exception as exc:
        errors.append(f'{type(exc).__name__}: {exc}')
        traceback.print_exc()
    finally:
        warm_ms=round((time.monotonic()-started)*1000)
        warm_errors=errors
        with lock:
            warming=False
        print(f'[preload] {engine["status"]} · {warm_ms} ms'
              + (f' · {"; ".join(errors)}' if errors else ''),flush=True)


def warm_async():
    global warming,warm_ms,warm_errors
    with lock:
        if warming or upgrading:
            return False
        warming=True
        warm_ms=None
        warm_errors=[]
    threading.Thread(target=warm,daemon=True,name='model-preload').start()
    return True


def _missing_gpu_models_fast():
    module = sys.modules.get('accelerator')
    if module and hasattr(module, 'missing_gpu_models'):
        return module.missing_gpu_models()
    if not (BASE / 'models' / 'vision_encoder.onnx').is_file():
        return [{
            'file': 'vision_encoder.onnx',
            'model': 'vision_encoder',
            'label': '精细轮廓编码器 (SlimSAM GPU)',
        }]
    return []


def _download_gpu_models_worker():
    global downloading_models, download_status, download_error
    import urllib.request
    import accelerator
    try:
        missing = accelerator.missing_gpu_models()
        for idx, item in enumerate(missing, 1):
            info = accelerator.GPU_MODEL_FILES[item['file']]
            target = accelerator.MODELS / info['file']
            temp = target.with_suffix(target.suffix + '.part')
            last_exc = None
            for url in info['urls']:
                try:
                    host = 'HuggingFace' if 'huggingface.co' in url else '镜像源'
                    download_status = f'正在从 {host} 下载 {info["file"]} ({idx}/{len(missing)})…'
                    req = urllib.request.Request(url, headers={'User-Agent': 'Feet-Detector/2.1'})
                    with urllib.request.urlopen(req, timeout=30) as resp, temp.open('wb') as out:
                        total = int(resp.headers.get('Content-Length') or 0)
                        got = 0
                        while True:
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)
                            got += len(chunk)
                            if total > 0:
                                pct = min(99, round(got * 100 / total))
                                download_status = f'正在下载 {info["file"]} · {pct}% ({got // (1024*1024)}/{total // (1024*1024)} MB)'
                            else:
                                download_status = f'正在下载 {info["file"]} · {got // (1024*1024)} MB'
                    if temp.stat().st_size < 1024 * 1024:
                        raise RuntimeError('下载的文件不完整')
                    temp.replace(target)
                    last_exc = None
                    break
                except Exception as exc:
                    last_exc = exc
                    temp.unlink(missing_ok=True)
            if last_exc is not None:
                raise RuntimeError(f'{info["file"]} 下载失败：{last_exc}')
        # Drop any CPU-quantized segmenter so the next run picks up the GPU encoder.
        if analyzer is not None:
            with analyzer._segment_lock:
                old_seg = analyzer.__dict__.get('segment')
                if old_seg is not None and old_seg.encode.name == 'vision_encoder_quantized':
                    analyzer.__dict__.pop('segment', None)
                    accelerator.providers.pop('vision_encoder_quantized', None)
        accelerator.warnings.pop('vision_encoder_quantized', None)
        download_status = ''
        download_error = None
    except Exception as exc:
        download_error = str(exc)
        download_status = ''
    finally:
        with _download_guard:
            downloading_models = False


def engine_state():
    module=sys.modules.get('accelerator')
    provs=dict(getattr(module,'providers',{})) if module else {}
    reasons=dict(getattr(module,'warnings',{})) if module else {}
    missing=_missing_gpu_models_fast()
    core_set=set(getattr(module,'CORE_MODELS',(
        'footyolo','foot','yolox','rtmw-dw-x-l',
        'vision_encoder','vision_encoder_sliced','vision_encoder_quantized',
        'prompt_encoder_mask_decoder',
    )))
    mode=engine.get('mode','cpu')
    degraded=[]
    if mode!='cpu':
        for name,prov in provs.items():
            if name in core_set and (prov=='CPU' or name=='vision_encoder_quantized'):
                degraded.append(name)
        if mode=='trt' and 'footyolo' in provs and provs['footyolo']!='TensorRT' and not upgrading:
            if 'footyolo' not in degraded:
                degraded.append('footyolo')
    if warming or upgrading or downloading_models:
        health='busy'
    elif mode=='cpu':
        health='cpu'
    elif degraded or upgrade_error or warm_errors or missing or any(k in core_set for k in reasons):
        health='degraded'
    elif mode=='trt' and provs.get('footyolo')=='TensorRT':
        health='trt'
    elif any(provs.get(k) in ('CUDA','TensorRT') for k in core_set):
        health='cuda'
    else:
        health='idle'
    return dict(engine,providers=provs,fallback=list(reasons),reasons=reasons,
                missing_gpu_models=missing,degraded_models=degraded,health=health,
                warming=warming,warm_ms=warm_ms,warm_errors=list(warm_errors),
                upgrading=upgrading,upgrade_ms=upgrade_ms,upgrade_error=upgrade_error,
                downloading=downloading_models,download_status=download_status,
                download_error=download_error)


def check():
    while pause.is_set() and not stop.is_set():
        stop.wait(.2)
    if stop.is_set(): raise InterruptedError()


def files():
    if not ROOT.is_dir(): raise ValueError(f'无法读取 {ROOT}，请检查磁盘连接')
    for folder,dirs,names in ROOT.walk(on_error=raise_error):
        dirs[:] = sorted(n for n in dirs if folder/n != CACHE and not (folder/n).is_junction()
                         and not (folder/n).is_symlink())
        for name in sorted(names):
            path = folder/name
            if path.suffix.lower() in ('.png','.jpg','.jpeg') and not path.is_symlink():
                yield path


def raise_error(error):
    raise error


def decoded_rgb(origin):
    """Load before the source file closes. Avoid copying already oriented RGB pixels."""
    if origin.getexif().get(274,1) != 1:
        origin = ImageOps.exif_transpose(origin)
    if origin.mode != 'RGB':
        return origin.convert('RGB')
    origin.load()
    return origin


def read_rgb(path):
    with Image.open(path) as origin:
        if origin.format not in ('JPEG','PNG','MPO'):
            raise ValueError('文件内容不是 JPEG 或 PNG')
        return decoded_rgb(origin)


def read_image(path, thumbnail=False):
    with Image.open(path) as origin:
        if origin.format not in ('JPEG','PNG','MPO'): raise ValueError('文件内容不是 JPEG 或 PNG')
        ex = origin.getexif()
        extra = ex.get_ifd(34665) if 34665 in ex else {}
        info = {k:str(v) for k,v in [('设备',ex.get(272)),('拍摄时间',extra.get(36867,ex.get(306))),
            ('ISO',extra.get(34855)),('焦距 (mm)',extra.get(37386)),('光圈',extra.get(33437)),
            ('曝光 (s)',extra.get(33434))] if v is not None}
        if thumbnail:
            size=origin.size[::-1] if ex.get(274) in (5,6,7,8) else origin.size
            origin.draft('RGB',(740,740))
            origin.thumbnail((740,740))
            return ImageOps.exif_transpose(origin).convert('RGB'),info,size
        return decoded_rgb(origin),info


def stamp(p):
    st=p.stat()
    return f'{st.st_size}_{st.st_mtime_ns}'


def save_thumb(im,token):
    temp=CACHE/f'{token}.{threading.get_ident()}.part'
    im.save(temp,format='JPEG',quality=87)
    temp.replace(CACHE/(token+'.jpg'))


def index(path):
    key=stamp(path)
    with db() as c:
        old=c.execute('SELECT * FROM images WHERE path=?',(str(path),)).fetchone()
    if old and old['stamp']==key and (CACHE/(old['token']+'.jpg')).exists():
        if old['version']==VERSION and old['analysis']:
            if not json.loads(old['analysis'])['pixels'] or (CACHE/(old['token']+'.png')).exists():
                return None
        return old['token']
    with path.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
    im,meta,(w,h)=read_image(path,thumbnail=True)
    token=digest[:32]
    save_thumb(im,token)
    with db() as c:
        c.execute('''INSERT INTO images(path,stamp,token,digest,w,h,bytes,exif) VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(path) DO UPDATE SET stamp=excluded.stamp,token=excluded.token,
            digest=excluded.digest,w=excluded.w,h=excluded.h,bytes=excluded.bytes,exif=excluded.exif,
            active=1,analysis=CASE WHEN images.digest=excluded.digest THEN images.analysis END,
            version=CASE WHEN images.digest=excluded.digest THEN images.version END''',
            (str(path),key,token,digest,w,h,path.stat().st_size,json.dumps(meta)))
    return token


def failure(name,e,job=None):
    traceback.print_exc()
    errors=(state if job is None else job)['errors']
    if len(errors)<100: errors.append(f'{name} · {e}')


_INDEX_LOCKS = [threading.Lock() for _ in range(32)]


def fast_token(path_str, stamp_key):
    raw = f'{os.path.normcase(path_str)}\0{stamp_key}'.encode('utf-8', 'surrogatepass')
    return hashlib.blake2b(raw, digest_size=16).hexdigest()


def scan_entries(base=None):
    target = ROOT if base is None else base
    if not target.is_dir():
        raise ValueError(f'无法读取 {target}，请检查磁盘连接')
    cache_norm = os.path.normcase(str(CACHE))
    stack = [str(target)]
    while stack:
        if import_stop.is_set():
            return
        current_dir = stack.pop()
        subdirs = []
        file_entries = []
        try:
            with os.scandir(current_dir) as it:
                for entry in it:
                    if entry.is_symlink() or getattr(entry, 'is_junction', lambda: Path(entry.path).is_junction())():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if os.path.normcase(entry.path) != cache_norm:
                            subdirs.append(entry.path)
                    elif entry.name.lower().endswith(('.png', '.jpg', '.jpeg')):
                        st = entry.stat(follow_symlinks=False)
                        file_entries.append((entry.name, entry.path, f'{st.st_size}_{st.st_mtime_ns}', st.st_size))
        except OSError as e:
            raise_error(e)
        file_entries.sort(key=lambda x: x[0])
        for _, full_path, st_key, size in file_entries:
            yield full_path, st_key, size
        subdirs.sort(reverse=True)
        stack.extend(subdirs)


def ensure_indexed(image_id, publish_change=False):
    """Lazily decode thumbnail, dimensions, and EXIF on demand when an image is viewed or analyzed."""
    guard = _INDEX_LOCKS[int(image_id) % len(_INDEX_LOCKS)]
    with guard:
        with db() as c:
            row = c.execute('SELECT * FROM images WHERE id=? AND active=1', (image_id,)).fetchone()
        if not row:
            return None
        path = Path(row['path'])
        if not path.is_file() or path.is_symlink():
            return None
        key = stamp(path)
        stamp_changed = (row['stamp'] != key)
        tok = fast_token(str(path), key) if (stamp_changed or not row['token']) else row['token']
        thumb_file = CACHE / (tok + '.jpg')
        if not stamp_changed and row['w'] and row['h'] and thumb_file.is_file():
            return row
        im, meta, (w, h) = read_image(path, thumbnail=True)
        if not thumb_file.is_file() or stamp_changed:
            save_thumb(im, tok)
        size = path.stat().st_size
        with db() as c:
            if stamp_changed:
                c.execute('''UPDATE images SET stamp=?, token=?, digest='', w=?, h=?, bytes=?, exif=?,
                    analysis=NULL, version=NULL WHERE id=?''',
                    (key, tok, w, h, size, json.dumps(meta), image_id))
            else:
                c.execute('''UPDATE images SET token=?, w=?, h=?, bytes=?, exif=? WHERE id=?''',
                    (tok, w, h, size, json.dumps(meta), image_id))
            updated = c.execute('SELECT * FROM images WHERE id=?', (image_id,)).fetchone()
    if publish_change:
        publish(image_id)
    return updated


def import_files():
    """Register all filenames in one fast batch transaction; defer thumbnail decoding until viewed."""
    with db() as c:
        old = {r['path']: r for r in c.execute('SELECT id,path,stamp,token,active FROM images')}
    inserts = []
    changed_rows = []
    activate_ids = []
    seen_paths = set()
    for full_path, st_key, size in scan_entries():
        if import_stop.is_set():
            return
        seen_paths.add(full_path)
        row = old.get(full_path)
        if row is None:
            inserts.append((full_path, st_key, fast_token(full_path, st_key), '', 0, 0, size, '{}'))
        elif row['stamp'] != st_key:
            changed_rows.append((st_key, fast_token(full_path, st_key), size, row['id']))
        elif not row['active']:
            activate_ids.append((row['id'],))
    inactive = [(r['id'],) for p, r in old.items() if r['active'] and p not in seen_paths]
    if import_stop.is_set():
        return
    with db() as c:
        if inserts:
            c.executemany(
                '''INSERT INTO images(path,stamp,token,digest,w,h,bytes,exif,active)
                   VALUES (?,?,?,?,?,?,?,?,1)
                   ON CONFLICT(path) DO UPDATE SET stamp=excluded.stamp, token=excluded.token,
                   digest='', w=0, h=0, bytes=excluded.bytes, exif='{}', active=1,
                   analysis=NULL, version=NULL''',
                inserts,
            )
        if changed_rows:
            c.executemany(
                '''UPDATE images SET stamp=?, token=?, digest='', w=0, h=0, bytes=?, exif='{}',
                   active=1, analysis=NULL, version=NULL WHERE id=?''',
                changed_rows,
            )
        if activate_ids:
            c.executemany('UPDATE images SET active=1 WHERE id=?', activate_ids)
        if inactive:
            c.executemany('UPDATE images SET active=0 WHERE id=?', inactive)
        if state.get('running') and state.get('scope') in ('global', 'force'):
            active_rows = c.execute('SELECT id,path FROM images WHERE active=1 ORDER BY path').fetchall()
        else:
            active_rows = ()
    importing.update(done=len(seen_paths))
    if active_rows:
        with stream:
            ready.extend(r['id'] for r in active_rows if Path(r['path']).is_relative_to(ROOT))
            stream.notify_all()
    if inserts or changed_rows or activate_ids or inactive:
        publish()


def run_import():
    try:
        import_files()
        importing.update(phase='部分导入失败' if importing['errors'] else '导入完成')
    except Exception as e:
        failure('导入',e,importing)
        importing.update(phase='导入失败')
    finally:
        with stream:
            importing.update(running=False)
            stream.notify_all()


def detection_ids(scope,ids):
    if scope=='page':
        yield from ids
        return
    if importing['running']:
        offset=0
        while True:
            check()
            with stream:
                if offset==len(ready) and importing['running']:
                    state.update(phase='等待新图片')
                    stream.wait(.4)
                    continue
                batch=ready[offset:offset+128]
            if not batch: return
            offset+=len(batch)
            yield from batch
    else:
        with db() as c:
            active=c.execute('SELECT id,path FROM images WHERE active=1 ORDER BY path').fetchall()
        yield from (r['id'] for r in active if Path(r['path']).is_relative_to(ROOT))


def detect(scope,ids):
    label='本页检测' if scope=='page' else '全局检测'
    state.update(phase='准备检测')
    elapsed=0
    with db() as reader:
        for row_id in detection_ids(scope,ids):
            check()
            row=reader.execute('SELECT * FROM images WHERE id=? AND active=1',(row_id,)).fetchone()
            if not row: continue
            path=Path(row['path'])
            try:
                if not path.resolve().is_relative_to(ROOT) or path.is_symlink():
                    raise ValueError('文件路径已变化')
                if not row['w'] or not row['h'] or stamp(path)!=row['stamp']:
                    row = ensure_indexed(row_id, publish_change=True)
                    if not row: continue
                token=row['token']
                if scope=='global' and row['analysis'] and row['version']==VERSION:
                    if not json.loads(row['analysis'])['pixels'] or (CACHE/(token+'.png')).exists():
                        continue
                state.update(total=state['total']+1,phase=label if analyzer is not None else '加载模型')
                load_started=time.monotonic()
                model=ensure_models(('foot_yolo','pose'))
                model.checkpoint=check
                model.timings={}
                load_ms=round((time.monotonic()-load_started)*1000)
                check()
                state.update(phase=label)
                began=time.monotonic()
                mask=CACHE/(token+'.new.png')
                result=model.analyze_path(path,mask,read_image)
                check()
                write_start=time.monotonic()
                if stamp(path)!=row['stamp']: raise ValueError('检测期间原图已变化，请刷新图库')
                if result['pixels']: mask.replace(CACHE/(token+'.png'))
                else: (CACHE/(token+'.png')).unlink(missing_ok=True)
                with db() as c:
                    c.execute('UPDATE images SET analysis=?,version=? WHERE id=? AND token=?',
                              (json.dumps(result),VERSION,row_id,token))
                state['timings']=dict(model.timings,load=load_ms+model.timings.get('load',0),write=round((time.monotonic()-write_start)*1000))
                publish(row_id)
                elapsed+=time.monotonic()-began
                done=state['done']+1
                state.update(done=done,seconds=round(elapsed/done,2))
            except InterruptedError:
                raise
            except Exception as e:
                failure(path.name,e)
                if analyzer is None: break
    check()
    state.update(phase='检测完成' if state['total'] else '没有待检测图片')


def run_job(scope, ids=()):
    if scope=='scan':
        run_import()
        return
    try:
        detect(scope,ids)
        if state['errors']: state.update(phase='部分失败')
    except InterruptedError:
        state.update(phase='已停止')
    except Exception as e:
        failure('检测',e)
        state.update(phase='失败')
    finally:
        state.update(running=False,paused=False)
        with result_ready:
            result_ready.notify_all()


def start(scope='scan',ids=()):
    global worker,import_worker
    with lock:
        if state['running']: return False
        if scope=='scan':
            if importing['running']: return False
            import_stop.clear()
            ready.clear()
            importing.update(running=True,phase='导入中',done=0,errors=[])
            import_worker=threading.Thread(target=run_import,daemon=True)
            import_worker.start()
            return True
        pause.clear()
        stop.clear()
        state.update(scope=scope,stage='detect',live_owner=None,timings={},running=True,paused=False,phase='准备检测',seconds=0,
                     done=0,total=0,expected=len(ids),errors=[])
        worker=threading.Thread(target=run_job,args=(scope,ids),daemon=True)
        worker.start()
        return True


def choose_directory(title='选择图库目录'):
    return choose_folder.select(ROOT, title=title)

def change_library(path):
    global ROOT
    target = Path(path).resolve(strict=True)
    if target.is_relative_to(CACHE):
        raise ValueError('请避开图库自身的缩略图缓存目录')
    with os.scandir(target) as entries:
        next(entries,None)
    with lock:
        import_stop.set()
        if importing['running']:
            import_worker.join()
        if state['running']:
            stop.set()
            pause.clear()
            worker.join()
        with db() as c:
            c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES ('library',?)",(str(target),))
        ROOT = target
        if str(ROOT) not in approved: approved.append(str(ROOT))
        state.update(live_owner=None,timings={},running=False,paused=False,done=0,total=0,errors=[],phase='就绪',seconds=0)
        import_stop.clear()
        ready.clear()
        importing.update(running=True,phase='导入中',done=0,errors=[])
        run_import()
        publish()

@app.post('/api/choose-folder')
def choose_folder_route():
    if not networking.local(): abort(403)
    if not picker.acquire(blocking=False):
        choose_folder.focus_active_picker()
        return jsonify(error='目录选择窗口已打开，已切到屏幕最前'),409
    try:
        path = choose_directory()
        if not path:
            return jsonify(cancelled=True)
        change_library(path)
        return jsonify(root=str(ROOT))
    except subprocess.CalledProcessError:
        return jsonify(error='无法打开系统目录选择窗口'),500
    except (OSError,ValueError) as e:
        return jsonify(error=f'无法选择该目录 · {e}'),400
    finally:
        picker.release()

networking.configure(app)
approved=[str(ROOT)]


@app.get('/')
def home():
    return app.send_static_file('index.html')


@app.get('/api/directories')
def directories():
    return jsonify(paths=list(approved))


@app.post('/api/directory')
def switch_known():
    path=request.json.get('path')
    if path not in approved: abort(403)
    try:
        change_library(path)
    except (OSError,ValueError) as e:
        return jsonify(error=str(e)),400
    return jsonify(root=str(ROOT))


@app.post('/api/download-gpu-models')
def download_gpu_models():
    global downloading_models, download_status, download_error
    if not networking.local(): abort(403)
    with lock:
        if state['running'] or warming or upgrading:
            return jsonify(error='请等当前任务或引擎切换完成后再下载模型'),409
        with _download_guard:
            if downloading_models:
                return jsonify(engine_state())
            if not _missing_gpu_models_fast():
                download_error=None
                download_status=''
                return jsonify(engine_state())
            downloading_models=True
            download_error=None
            download_status='准备下载缺失的 GPU 模型…'
            threading.Thread(target=_download_gpu_models_worker,daemon=True,name='gpu-model-download').start()
    return jsonify(engine_state())


@app.post('/api/engine')
def set_engine():
    global analyzer,upgrade_error,upgrade_ms,warm_ms,warm_errors
    if not networking.local(): abort(403)
    mode=request.json.get('mode')
    if mode not in ('cpu','cuda','trt'): abort(400)
    with lock:
        if state['running'] or warming or upgrading or downloading_models:
            return jsonify(error='请等当前任务、预热、下载或 TensorRT 后台加载结束'),409
        if mode!=engine['mode'] or request.json.get('reload'):
            with model_lock:
                analyzer=None
                if 'studio_pipeline' in sys.modules:
                    sys.modules['studio_pipeline']._release_classifier()
                engine.update(mode=mode,status='等待加载',steps={},cache_status='',upgrade_phase='')
                upgrade_error=upgrade_ms=warm_ms=None
                warm_errors=[]
                module=sys.modules.get('accelerator')
                if module:
                    module.providers.clear()
                    module.warnings.clear()
                with db() as c:
                    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES ('engine',?)",(mode,))
        if request.json.get('warm'): warm_async()
    return jsonify(engine_state())


@app.get('/api/list')
def gallery():
    return gallery_response(gallery_payload())


def gallery_response(payload):
    response = jsonify(payload)
    if payload['full'] and response.calculate_content_length() > 65536:
        response.vary.add('Accept-Encoding')
        if request.accept_encodings['gzip'] > 0:
            response.set_data(gzip.compress(response.get_data(), compresslevel=1))
            response.headers['Content-Encoding'] = 'gzip'
    return response


def gallery_payload(studio=False):
    """Build a single snapshot. Fetch only the active stage, never both large JSON blobs."""
    since=request.args.get('since',type=int)
    with revision_lock:
        root=ROOT
        cursor=revision
        full=(request.args.get('instance')!=instance or since is None or since>cursor or
              (history and since<history[0][0]-1))
        changes=set()
        if not full:
            for seq,k in reversed(history):
                if seq<=since:
                    break
                changes.add(k)
                if k is None or len(changes)>800:
                    break
        full=bool(full or None in changes or len(changes)>800)
    payload = dict(items=[],root=str(root),state=state.copy(),importing=importing.copy(),
                   engine=engine_state(),local=networking.local(),full=full,instance=instance,revision=cursor)
    if not full and not changes:
        return payload
    fields = 'i.id,i.path,i.w,i.h,i.bytes,i.token,i.rating,i.fav,i.hidden,i.exif'
    join = ''
    analysis = 'CASE WHEN i.version=? THEN i.analysis END'
    if studio:
        join = ' LEFT JOIN studio_work w ON w.image_id=i.id AND w.token=i.token'
        fields += ',w.stage,w.manual'
        analysis = ("CASE WHEN w.stage='detected' THEN w.detection "
                    "WHEN w.stage='evaluated' AND w.evaluation!='' THEN w.evaluation "
                    "ELSE "+analysis+" END")
        fields += ",CASE WHEN w.stage='evaluated' AND w.evaluation!='' THEN 1 ELSE 0 END AS evaluated"
    args = [VERSION]
    with db() as db_check:
        have_quick = db_check.execute("SELECT 1 FROM sqlite_master WHERE name='quick_boxes'").fetchone()
    if have_quick:
        join += ' LEFT JOIN quick_boxes q ON q.image_id=i.id AND q.token=i.token AND q.version=?'
        args.append(QUICK_VERSION)
        analysis = 'COALESCE(NULLIF('+analysis+",''),q.result)"
    query = f'SELECT {fields},{analysis} AS result FROM images i{join} WHERE i.active=1'
    if full:
        query += ' ORDER BY i.path'
    else:
        query += ' AND i.id IN ('+','.join('?' for _ in changes)+')'
        args.extend(changes)
    counts = Counter()
    folders = {}
    with db() as c:
        for r in c.execute(query,args):
            folder,name = os.path.split(r['path'])
            if folder not in folders:
                try:
                    folders[folder] = str(Path(folder).relative_to(root))
                except ValueError:
                    folders[folder] = None
            if folders[folder] is None:
                continue
            item={key:r[key] for key in ('id','path','w','h','bytes','token','rating','fav','hidden')}
            item.update(name=name,folder=folders[folder],exif=json.loads(r['exif'] or '{}'))
            result = None
            if r['result']:
                try:
                    result = json.loads(r['result'])
                except ValueError:
                    pass
            if not isinstance(result,dict):
                result = dict(status='未检出' if studio and r['stage']=='detected' else '待分析',feet=[])
            item.update(result)
            if studio:
                item['_stage'] = r['stage']
                item['_manual'] = r['manual']
                item['_evaluated'] = bool(r['evaluated'])
            for foot in item.get('feet') or []:
                foot.pop('surfaces',None)
                foot.pop('keypoints',None)
            counts[r['token']] += 1
            payload['items'].append(item)
    for item in payload['items']:
        item['dup'] = counts[item['token']] > 1
    return payload


@app.get('/shared/live.js')
def live_script():
    return send_file(BASE/'ui'/'live.js', max_age=0)


@app.get('/api/live-result')
def live_result():
    from flask import Response
    from live_queue import events
    if not live_slots.acquire(blocking=False):
        return '',503
    return Response(events(sys.modules[__name__],request.args.get('since',type=int)),
                    mimetype='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})


@app.post('/api/live-page')
def live_page():
    from live_queue import submit
    try:
        return jsonify(status=submit(sys.modules[__name__],request.get_json() or {}))
    except ValueError as exc:
        return jsonify(error=str(exc)),400


@app.post('/api/fine')
def fine_job():
    from gallery_jobs import start_fine
    try:
        start_fine(sys.modules[__name__],request.get_json() or {})
    except ValueError as exc:
        return jsonify(error=str(exc)),409
    return jsonify(state)


@app.post('/api/resegment')
def resegment_job():
    from resegment import start as start_masks
    try:
        start_masks(sys.modules[__name__],request.json)
    except ValueError as exc:
        return jsonify(error=str(exc)),409
    return jsonify(state)


@app.post('/api/control')
def control():
    action = request.json['action']
    if action in ('scan','page','global','force'):
        ids = request.json.get('ids',[])
        if action=='page' and (not isinstance(ids,list) or not 1<=len(ids)<=10 or
                              any(type(k)!=int or k<1 for k in ids) or len(set(ids))!=len(ids)):
            return jsonify(error='本页应有 1 到 10 张图片'),400
        with lock:
            if request.json.get('root',str(ROOT))!=str(ROOT):
                return jsonify(error='图库已切换，请刷新页面'),409
            if warming and action!='scan':
                return jsonify(error='模型正在预热，请稍候'),409
            if not start(action,tuple(ids) if action=='page' else ()):
                return jsonify(error='已有任务运行中'),409
    elif action=='pause': pause.set();state.update(paused=True)
    elif action=='resume': pause.clear();state.update(paused=False)
    elif action=='stop': stop.set();pause.clear();state.update(phase='正在停止',paused=False)
    else: abort(400)
    return jsonify(state)

@app.post('/api/rate/<int:id>')
def rate(id):
    updates = {k:v for k,v in request.json.items() if k in ('rating','fav','hidden') and type(v)==int and 0<=v<=(5 if k=='rating' else 1)}
    if not updates: abort(400)
    with db() as c:
        row=c.execute('SELECT path FROM images WHERE id=? AND active=1',(id,)).fetchone()
        if not row or not Path(row[0]).is_relative_to(ROOT): abort(404)
        for k,v in updates.items():
            c.execute(f'UPDATE images SET {k}=? WHERE id=?',(v,id))
    publish(id)
    return jsonify(updates)

@app.get('/asset/<int:id>/<kind>')
def media(id,kind):
    with db() as c:
        row = c.execute('SELECT * FROM images WHERE id=? AND active=1',(id,)).fetchone()
    if not row: abort(404)
    p = Path(row['path'])
    if not p.resolve().is_relative_to(ROOT) or p.suffix.lower() not in ('.jpg','.jpeg','.png'): abort(404)
    if kind=='original': return send_file(p)
    if kind not in ('thumb','mask'): abort(404)
    if kind=='thumb':
        file = CACHE/(row['token']+'.jpg')
        if not row['w'] or not row['h'] or not file.is_file():
            row = ensure_indexed(id, publish_change=False)
            if not row: abort(404)
            file = CACHE/(row['token']+'.jpg')
    else:
        suffix = '.studio.png' if request.args.get('m','').startswith('studio-') else '.png'
        file = CACHE/(row['token']+suffix)
    if not file.is_file() or file.resolve().parent!=CACHE: abort(404)
    return send_file(file,max_age=86400 if kind=='thumb' else 0)

if __name__=='__main__':
    if '--scan' in sys.argv:
        run_job('scan')
        if not importing['errors'] and ('--detect' in sys.argv or '--force' in sys.argv):
            run_job('force' if '--force' in sys.argv else 'global')
        print(importing,state)
        sys.exit(bool(state['errors'] or importing['errors']))
    sys.path.insert(0,str(BASE/'local_lib'))
    from waitress import create_server
    port=int(os.getenv('FEET_PORT','5876'))
    server=create_server(app,host='127.0.0.1',port=port,threads=24)
    start()
    # Only load the fast detector by default.
    # Live detection waits for warming to finish; FEET_PRELOAD=0 keeps the
    # old on-demand loading behavior (for example when sharing the GPU).
    if os.getenv('FEET_PRELOAD','1')!='0':
        warm_async()
    threading.Thread(target=networking.serve_lan,args=(app,int(os.getenv('FEET_LAN_PORT',str(port+1)))),daemon=True).start()
    print(f'Local http://127.0.0.1:{port}/',flush=True)
    if '--quiet' not in sys.argv:
        webbrowser.open(f'http://127.0.0.1:{port}/')
    server.run()
