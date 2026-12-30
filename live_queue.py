"""One reusable inference thread, with a replaceable page of pending ids."""
from gallery_jobs import QUICK_VERSION, quick_job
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
        self.urgent = set()
        self.closed = False
        self.finished = threading.Event()

    def join(self):
        self.finished.wait()

    def replace(self, ids):
        # Page refreshes must not undo explicit viewer clicks.
        pinned = [i for i in self.pending if i in self.urgent]
        self.pending = deque(pinned + [i for i in ids if i not in self.seen and i not in self.urgent])
        self.core.state.update(expected=len(self.seen)+len(self.pending))

    def prioritize(self, image_id):
        if image_id in self.seen:
            return
        if image_id in self.pending:
            self.pending.remove(image_id)
        self.urgent.add(image_id)
        self.pending.appendleft(image_id)
        self.core.state.update(expected=len(self.seen)+len(self.pending))

    def __iter__(self):
        while True:
            self.core.check()
            with _guard:
                if not self.pending:
                    self.closed = True
                    return
                image_id = self.pending.popleft()
                self.urgent.discard(image_id)
                self.seen.add(image_id)
            yield image_id


def _serve():
    while True:
        page = _inbox.get()
        core = page.core
        try:
            quick_job(core,page)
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
    whole = data.get('scope') == 'all'
    ids = [] if whole else data.get('ids')
    owner = data.get('owner')
    if (not isinstance(ids,list) or len(ids)>120 or any(type(i)!=int or i<=0 for i in ids)
            or not isinstance(owner,str) or not 1<=len(owner)<=64):
        raise ValueError('无效的页面队列')
    ids = list(dict.fromkeys(ids))
    priority = data.get('priority') is True
    if priority and len(ids) != 1:
        raise ValueError('一次只能优先处理一张')
    pipeline = sys.modules.get('studio_pipeline')
    with core.lock:
        if data.get('root') != str(core.ROOT):
            return 'refresh'
        # Let startup prewarming finish before auto detection claims the
        # inference thread; the page queue will be retried by the UI.
        if core.warming:
            return 'warming'
        if core.state['running'] and core.state.get('stage') == 'quick_all' and not priority:
            return 'busy'
        if whole and core.state['running'] and core.state.get('paused'):
            return 'paused'
        if priority and core.state['running']:
            if core.stop.is_set() or core.state.get('paused'):
                return 'paused'
            if core.state.get('stage') == 'fine':
                return 'queued' if core.fine_queue.prioritize(ids[0]) else 'outside'
        if core.state['running'] and (core.worker is not _current or not _current
                                     or (not priority and not whole and owner != _current.owner) or core.stop.is_set()):
            return 'busy'
        if ids or whole:
            with core.db() as db:
                marks = ','.join('?' for _ in ids)
                restriction = '' if whole else f'AND i.id IN ({marks})'
                query = f"""SELECT i.id,i.path FROM images i
                    WHERE i.active=1 {restriction}
                    AND (i.version IS NOT ? OR i.analysis IS NULL OR i.analysis='')"""
                if pipeline:
                    query += """ AND NOT EXISTS (
                        SELECT 1 FROM studio_work w WHERE w.image_id=i.id
                        AND w.token=i.token AND w.stage IN ('detected','evaluated'))"""
                query += ''' AND NOT EXISTS (SELECT 1 FROM quick_boxes q WHERE q.image_id=i.id
                             AND q.token=i.token AND q.version=?)'''
                if whole:
                    query += ' ORDER BY i.path'
                pending = {r['id']:None for r in db.execute(query,(*ids,core.VERSION,QUICK_VERSION))
                           if Path(r['path']).is_relative_to(core.ROOT)}
            ids = list(pending) if whole else [i for i in ids if i in pending]
        if (whole or priority) and not ids:
            return 'empty'
        with _guard:
            if core.state['running']:
                if _current.closed:
                    return 'busy'
                if whole:
                    # Extend the current page without restarting the photo in flight.
                    ids = list(dict.fromkeys([*_current.pending, *ids]))
                    core.state.update(scope='all',stage='quick_all',live_owner=None,phase='全库粗检中')
                    _current.replace(ids)
                elif priority:
                    _current.prioritize(ids[0])
                else:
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
            core.state.update(scope='all' if whole else 'page',
                              stage='quick_all' if whole else 'quick',running=True,paused=False,
                              phase='加载快速识别模型',done=0,total=0,errors=[],seconds=0,
                              live_owner=None if whole else owner,timings={})
            if priority:
                page.prioritize(ids[0])
            else:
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
