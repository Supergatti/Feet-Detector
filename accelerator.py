"""ONNX sessions with explicit backend selection and per-model fallback."""
from pathlib import Path
import ctypes
import os
import sys
import threading
import onnxruntime as ort

BASE = Path(__file__).resolve().parent
MODELS = BASE/'models'
LIB = BASE/'local_lib'
sys.path.insert(0,str(LIB))
ENGINE = BASE/'data'/('engines-sliced' if os.getenv('FEET_SLICED_SAM')=='1' else 'engines')
BACKEND = os.getenv('FEET_BACKEND','cuda').lower()
providers = {}
warnings = {}
_handles = []
_guard = threading.Lock()
_ready = False
_vram = None

def prepare():
    global _ready
    with _guard:
        if _ready: return
        if os.name=='nt' and BACKEND!='cpu':
            dirs = [LIB/'tensorrt_libs', LIB/'tensorrt_cu12_libs']
            dirs += [Path(d) for d in os.getenv('PATH','').split(';') if 'CUDNN' in d.upper() or 'CUDA' in d.upper()]
            for path in dirs:
                if path.is_absolute() and path.is_dir():
                    _handles.append(os.add_dll_directory(str(path)))
                    # ONNX Runtime's TensorRT provider resolves its DLLs by name
                    # through the process PATH, not add_dll_directory.
                    os.environ['PATH'] = str(path)+';'+os.environ.get('PATH','')
            for lib in ['cudart64_12','cublasLt64_12','cublas64_12','cufft64_11','cudnn64_9']:
                try: _handles.append(ctypes.WinDLL(lib+'.dll'))
                except OSError: pass
        _ready=True

def total_vram():
    """Total GPU memory in bytes, or None when CUDA is not queryable."""
    global _vram
    if _vram is None:
        _vram = 0
        try:
            prepare()
            lib = ctypes.CDLL('cudart64_12.dll')
            lib.cudaMemGetInfo.argtypes = [ctypes.POINTER(ctypes.c_size_t)]*2
            free, total = ctypes.c_size_t(), ctypes.c_size_t()
            if lib.cudaMemGetInfo(ctypes.byref(free), ctypes.byref(total))==0:
                _vram = total.value
        except OSError:
            pass
    return _vram or None

def options():
    opts=ort.SessionOptions()
    opts.intra_op_num_threads=3
    opts.log_severity_level=3
    return opts

def engine_directory(path):
    name = path.stem.split('_')[0]
    if name in ('vision', 'text', 'prompt'):
        name = path.stem
    return ENGINE/f'{name}-{path.stat().st_size}-{ort.__version__}'


def engine_snapshot(path):
    # Timing files alone cannot be loaded as engines. ORT validates the
    # actual graph, device and engine compatibility when opening the session.
    try:
        result = {}
        for file in engine_directory(path).glob('*_fp16_sm*.engine'):
            stat = file.stat()
            if stat.st_size and file.is_file():
                result[file.name] = (stat.st_size, stat.st_mtime_ns)
        return result
    except OSError:
        return {}


class Session:
    def __init__(self,path, gpu=True, trt=False, backend=None, register=True):
        self.path=Path(path)
        # Explicit backend lets a background TRT copy be prepared while the
        # active analyzer is still serving with CUDA. None keeps global mode.
        self.backend=(backend or BACKEND).lower()
        self.register=register
        self.provider=None
        # Opt-in only. Keep the normal launcher and its reference models intact.
        compact=os.getenv('FEET_SLICED_SAM')=='1'
        # 4 GB cards cannot hold the full-size encoder inside the arena limit;
        # switch to the per-head sliced graph automatically.
        if os.getenv('FEET_SLICED_SAM') is None and gpu and self.backend!='cpu':
            vram=total_vram()
            compact=vram is not None and vram<=5*1024**3
        if compact and self.path.name=='vision_encoder.onnx':
            self.path=self.path.with_name('vision_encoder_sliced.onnx')
        self.name=self.path.stem.split('_')[0]
        if self.name in ('vision','text','prompt'): self.name=self.path.stem
        self.order=['CPUExecutionProvider']
        if gpu and self.backend!='cpu':
            prepare()
            if 'CUDAExecutionProvider' in ort.get_available_providers():
                self.order.insert(0,('CUDAExecutionProvider',dict(
                    device_id=0,arena_extend_strategy='kSameAsRequested',
                    gpu_mem_limit=(2000 if not compact else 900)*1024**2,
                    cudnn_conv_algo_search='HEURISTIC',cudnn_conv_use_max_workspace='0')))
                if trt and self.backend=='trt' and 'TensorrtExecutionProvider' in ort.get_available_providers():
                    try:
                        if os.name=='nt':
                            for name in ('nvinfer_10','nvinfer_plugin_10','nvonnxparser_10'):
                                _handles.append(ctypes.WinDLL(name+'.dll'))
                        directory=engine_directory(self.path)
                        directory.mkdir(exist_ok=True,parents=True)
                        config=dict(trt_engine_cache_enable=True,trt_engine_cache_path=str(directory),
                            trt_timing_cache_enable=True,trt_timing_cache_path=str(directory),
                            trt_fp16_enable=True,trt_max_workspace_size=256*1024**2,
                            trt_builder_optimization_level=1,trt_min_subgraph_size=12)
                        if compact and self.name=='yolox':
                            # Preserve all candidates. The native TensorRT TopK cannot take K > 3840.
                            config['trt_op_types_to_exclude']='TopK,NonMaxSuppression'
                        if self.name=='rtmw-dw-x-l':
                            for key in ('min','opt','max'):
                                config['trt_profile_'+key+'_shapes']='input:1x3x256x192'
                        self.order.insert(0,('TensorrtExecutionProvider',config))
                    except OSError as e:
                        warnings[self.name]='TensorRT 加载失败，尝试 CUDA · '+str(e)[:120]
        self._open()

    def _open(self):
        while self.order:
            try:
                self.session=ort.InferenceSession(str(self.path),options(),providers=self.order)
                self.session.disable_fallback()
                actual=self.session.get_providers()[0]
                if len(self.order)>1 and actual!=self.order[0][0]:
                    warnings[self.name]='加速后端不可用，已降级'
                    self.order.pop(0)
                    continue
                self.provider=actual.replace('ExecutionProvider','').replace('Tensorrt','TensorRT')
                if self.register:
                    providers[self.name]=self.provider
                return
            except Exception as e:
                if len(self.order)<2: raise
                warnings[self.name]=str(e)[:160]
                self.order.pop(0)

    def run(self,outputs,feeds):
        while True:
            try: return self.session.run(outputs,feeds)
            except Exception as e:
                if len(self.order)<2: raise
                warnings[self.name]=str(e)[:160]
                self.order.pop(0)
                self.session=None
                self._open()


def free_vram():
    """Bytes currently available to CUDA, or None if it cannot be queried."""
    try:
        prepare()
        lib=ctypes.CDLL('cudart64_12.dll')
        lib.cudaMemGetInfo.argtypes=[ctypes.POINTER(ctypes.c_size_t)]*2
        free,total=ctypes.c_size_t(),ctypes.c_size_t()
        if lib.cudaMemGetInfo(ctypes.byref(free),ctypes.byref(total))==0:
            return free.value
    except OSError:
        pass
    return None
