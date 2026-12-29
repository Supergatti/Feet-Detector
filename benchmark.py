"""Offline benchmark. Each backend gets an independent process, database and mask cache."""
import os, sys, json, time, threading, ctypes as ct, shutil, importlib.util
from pathlib import Path
from collections import Counter
from time import perf_counter as now
import psutil

base=Path(__file__).resolve().parent
mode=sys.argv[1]
assert mode in ('cpu','cuda','trt')
root=Path(r'E:\Test')
out=base/'data'/'benchmark'/sys.argv[2]
if out.parent.resolve()!=(base/'data'/'benchmark').resolve() or out.name in ('.','..'):
    raise ValueError('Choose a separate run name under data/benchmark')
out.mkdir(parents=True,exist_ok=True)
os.environ.update(FEET_LIBRARY=str(root),FEET_BACKEND=mode,FEET_PRELOAD='0',FEET_LAN='0')
shutil.copy2(base/'app.py',out/'app.py')
spec=importlib.util.spec_from_file_location('bench_app',out/'app.py')
app=importlib.util.module_from_spec(spec)
sys.modules['bench_app']=app
spec.loader.exec_module(app)
app.run_job('scan')
assert not app.importing['errors'],app.importing
with app.db() as con:
    data=con.execute("select path,token,w,h from images where active=1 order by path").fetchall()
assert len(data)==22 and all(Path(r[0]).suffix.lower()=='.jpg' for r in data)
print('INDEX',app.importing,flush=True)
report={'mode':mode,'dataset':[list(r) for r in data],'passes':[]}
proc=psutil.Process()
nv=ct.WinDLL('nvml.dll')
gpu=ct.c_void_p()
assert nv.nvmlInit_v2()==0 and nv.nvmlDeviceGetHandleByIndex_v2(0,ct.byref(gpu))==0
memory=(ct.c_ulonglong*3)()
def used():
    assert nv.nvmlDeviceGetMemoryInfo(gpu,ct.byref(memory))==0
    return memory[2]/1048576
pdh=ct.WinDLL('pdh.dll')
class Item(ct.Structure):
    _fields_=[('name',ct.c_wchar_p),('status',ct.c_uint),('value',ct.c_longlong)]
query,ctr=ct.c_void_p(),ct.c_void_p()
assert pdh.PdhOpenQueryW(None,0,ct.byref(query))==0
assert pdh.PdhAddEnglishCounterW(query,r'\GPU Process Memory(*)\Dedicated Usage',0,ct.byref(ctr))==0
pid='pid_'+str(os.getpid())+'_'
def dedicated():
    if pdh.PdhCollectQueryData(query):return 0
    size,count=ct.c_uint(),ct.c_uint()
    get=pdh.PdhGetFormattedCounterArrayW
    get(ctr,0x400,ct.byref(size),ct.byref(count),None)
    if not size.value:return 0
    buf=ct.create_string_buffer(size.value)
    if get(ctr,0x400,ct.byref(size),ct.byref(count),buf): return 0
    arr=ct.cast(buf,ct.POINTER(Item))
    return sum(arr[i].value for i in range(count.value) if arr[i].status in (0,1) and arr[i].name.startswith(pid))/1048576
done=threading.Event()
samples=[]
phase='idle'
def sample():
    while not done.is_set():
        samples.append([phase,now(),used(),dedicated(),proc.memory_info().rss/1048576])
        done.wait(.08)
thread=threading.Thread(target=sample,daemon=True)
thread.start()
time.sleep(.5)
def peaks(phase):
    values=[r for r in samples if r[0]==phase]
    return dict(samples=len(values),gpu_mib=max((r[2] for r in values),default=0),process_mib=max((r[3] for r in values),default=0),rss_mib=max((r[4] for r in values),default=0))
report['idle']=peaks('idle')
def save():
    (out/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    (out/'samples.json').write_text(json.dumps(samples))
phase='init'
t=now()
import accelerator
accelerator.ENGINE=out/'engines'
import vision
vision.BASE=out
os.environ['FEET_SLICED_SAM']='1' if 'sliced' in out.name else '0'
if 'trt' in out.name:
    accelerator.ENGINE=out.parent/'trt'/'engines'
model=app.get_analyzer()
report['init_sec']=now()-t
report['init']=peaks('init')
print('INIT',report['init_sec'],accelerator.providers,accelerator.warnings,flush=True)
save()
original= model.analyze_path
run=accelerator.Session.run
def track(self,*args):
    t0=now()
    result=run(self,*args)
    calls[self.name]+=1
    seconds[self.name]+=now()-t0
    return result
accelerator.Session.run=track
def process(path,*args):
    begin=now()
    result=original(path,*args)
    timings[path.name]=round(now()-begin,5)
    print(phase,path.name,timings[path.name],result['status'],flush=True)
    return result
model.analyze_path=process
for passno in range(int(sys.argv[3]) if len(sys.argv)>3 else 2):
    timings={}
    calls=Counter()
    seconds=Counter()
    app.state.update(done=0,total=0,errors=[],seconds=0)
    phase='batch'+str(passno)
    t=now()
    app.run_job('force')
    sec=now()-t
    with app.db() as con:
        results={Path(p).name:json.loads(a) for p,a in con.execute('select path,analysis from images where active=1') if a}
    entry={'seconds':sec,'files':timings,'calls':dict(calls),'stages':dict(seconds),'counts':dict(Counter(i['status'] for i in results.values())),
           'errors':app.state['errors'],'providers':dict(accelerator.providers),'warnings':dict(accelerator.warnings),**peaks(phase)}
    report['passes'].append(entry)
    print('BATCH',passno,sec,entry['counts'],entry['process_mib'],entry['gpu_mib'],entry['providers'],entry['warnings'],flush=True)
    save()
    assert len(timings)==len(results)==22 and not entry['errors'],app.state
done.set()
thread.join()
pdh.PdhCloseQuery(query)
nv.nvmlShutdown()
