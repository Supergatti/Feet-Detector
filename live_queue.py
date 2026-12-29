"""One reusable inference thread, with a replaceable page of pending ids."""
from collections import deque
import json
from pathlib import Path
from queue import SimpleQueue
import threading
import time
import sys

_inbox = SimpleQueue()
_guard = threading.Lock()
_thread = None
_current = None


class Page:
    def __init__(self, core, pipeline, owner):
        self.core = core
        self.pipeline = pipeline
        self.owner = owner
        self.pending = deque()
        self.seen = set()
        self.closed = False
        self.finished = threading.Event()

    def join(self):
        self.finished.wait()

    def replace(self, ids):
        self.pending = deque(i for i in ids if i not in self.seen)
        self.core.state.update(expected=len(self.seen)+len(self.pending))

    def __iter__(self):
        while True:
            self.core.check()
            with _guard:
                if not self.pending:
                    self.closed = True
                    return
                image_id = self.pending.popleft()
                self.seen.add(image_id)
            yield image_id


def _serve():
    while True:
        page = _inbox.get()
        core = page.core
        try:
            if page.pipeline:
                page.pipeline._run('detect',page)
            else:
                core.run_job('page',page)
        except Exception as exc:
            core.failure('自动检测',exc)
            core.state.update(running=False,paused=False,phase='失败')
        finally:
            page.finished.set()
            with core.result_ready:
                core.result_ready.notify_all()
            page = None


def submit(core, data):
    global _thread, _current
    ids = data.get('ids')
    owner = data.get('owner')
    if (not isinstance(ids,list) or len(ids)>120 or any(type(i)!=int or i<=0 for i in ids)
            or not isinstance(owner,str) or not 1<=len(owner)<=64):
        raise ValueError('无效的页面队列')
    ids = list(dict.fromkeys(ids))
    pipeline = sys.modules.get('studio_pipeline')
    with core.lock:
        if data.get('root') != str(core.ROOT):
            return 'refresh'
        if core.state['running'] and (core.worker is not _current or not _current
                                     or owner != _current.owner or core.stop.is_set()):
            return 'busy'
        if ids:
            with core.db() as db:
                marks = ','.join('?' for _ in ids)
                rows = db.execute(f'SELECT id,token,path,version,analysis FROM images WHERE active=1 AND id IN ({marks})',ids)
                rows = {r['id']:r for r in rows if Path(r['path']).is_relative_to(core.ROOT)}
            works = pipeline.get_works(ids) if pipeline else {}
            ids = [i for i in ids if i in rows and (
                pipeline._detect_needed(rows[i],works.get(i)) if pipeline else
                not (rows[i]['analysis'] and rows[i]['version']==core.VERSION))]
        with _guard:
            if core.state['running']:
                if _current.closed:
                    return 'busy'
                _current.replace(ids)
                return 'queued'
            if not ids:
                return 'empty'
            if _thread is None or not _thread.is_alive():
                _thread = threading.Thread(target=_serve,daemon=True,name='gallery-inference')
                _thread.start()
            core.stop.clear()
            core.pause.clear()
            page = Page(core,pipeline,owner)
            core.state.update(scope='page',stage='detect',running=True,paused=False,
                              phase='准备检测与分割',done=0,total=0,errors=[],seconds=0,
                              live_owner=owner,timings={})
            page.replace(ids)
            core.worker = _current = page
            _inbox.put(page)
            return 'queued'


def events(core, since):
    """Only transmit invalidations. The list endpoint supplies changed records."""
    last = None
    end = time.monotonic()+25
    try:
        while time.monotonic()<end:
            with core.result_ready:
                marker = (core.revision,core.state['running'],core.state['phase'],core.state['done'])
                if marker == last or (last is None and marker[0]==since and marker[1]):
                    core.result_ready.wait(timeout=1)
                current = (core.revision,core.state['running'],core.state['phase'],core.state['done'])
            if current != last:
                yield 'data: '+json.dumps(current)+'\n\n'
                last = current
            else:
                yield ': keep-alive\n\n'
            if not current[1]:
                break
            time.sleep(.08)
        yield 'event: renew\ndata: 1\n\n'
    finally:
        core.live_slots.release()

