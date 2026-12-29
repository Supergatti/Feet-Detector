"""Shared gallery job. Never call the detector or classifier."""
import json
from pathlib import Path
import sys
import threading
import time


def source(row, version):
    if row['stage'] == 'detected':
        return row['detection']
    if row['stage'] == 'evaluated' and row['evaluation']:
        return row['evaluation']
    if row['version'] == version:
        return row['analysis']


def start(core, data):
    scope = data.get('scope')
    ids = [data.get('id')] if scope == 'one' else data.get('ids')
    if scope not in ('page', 'one', 'all'):
        raise ValueError('未知任务范围')
    if scope != 'all' and (not isinstance(ids,list) or not 1 <= len(ids) <= 120
                           or any(type(i) != int or i < 1 for i in ids)):
        raise ValueError('请选择已有检测框的图片')
    with core.lock:
        if data.get('root') != str(core.ROOT):
            raise ValueError('图库已切换，请刷新页面')
        if core.state['running']:
            raise ValueError('已有任务运行中')
        with core.db() as db:
            studio = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='studio_work'").fetchone()
            if studio:
                query = """SELECT i.*, s.stage,s.detection,s.evaluation FROM images i
                           LEFT JOIN studio_work s ON s.image_id=i.id AND s.token=i.token"""
            else:
                query = 'SELECT i.*, NULL stage,NULL detection,NULL evaluation FROM images i'
            base_query = query
            query += ' WHERE i.active=1'
            params = ()
            if scope != 'all':
                query += ' AND i.id IN (' + ','.join('?' for _ in ids) + ')'
                params = tuple(ids)
            targets = []
            for row in db.execute(query, params):
                if not Path(row['path']).is_relative_to(core.ROOT):
                    continue
                raw = source(row, core.VERSION)
                try:
                    found = raw and json.loads(raw).get('feet')
                except (ValueError, AttributeError):
                    continue
                if found:
                    targets.append((row['id'], row['token']))
        if not targets:
            raise ValueError('范围内没有已有检测框的图片，请先检测')
        core.stop.clear()
        core.pause.clear()
        core.state.update(scope=scope,stage='resegment',live_owner=None,timings={},running=True,paused=False,
                          phase='加载分割模型',done=0,total=0,expected=len(targets),errors=[],seconds=0)
        core.worker = threading.Thread(target=run, args=(core, base_query,
                                                       targets), daemon=True)
        core.worker.start()


def refresh(core, segmenter, row):
    from segmentation import segment_feet
    from studio_scoring import apply_surface_metrics
    path = Path(row['path'])
    if path.is_symlink() or not path.resolve().is_relative_to(core.ROOT) or core.stamp(path) != row['stamp']:
        raise ValueError('原图已变化，请重新检测')
    raw = source(row, core.VERSION)
    result = json.loads(raw)
    feet = result['feet']
    im = core.read_rgb(path)
    if not feet or any(not (0 <= x < X <= im.width and 0 <= y < Y <= im.height)
                       for x,y,X,Y in (f['box'] for f in feet)):
        raise ValueError('检测框无效，请重新检测')
    token = row['token']
    output = core.CACHE / (token+'.png')
    # A fresh studio detection can coexist with an older, differently located
    # ordinary-gallery analysis. Keep the new detection's mask separate in that case.
    separate = False
    if row['stage'] == 'detected' and row['analysis'] and row['version'] == core.VERSION:
        old_feet = json.loads(row['analysis']).get('feet', [])
        separate = bool(old_feet and [f['box'] for f in old_feet] != [f['box'] for f in feet])
        if separate:
            output = core.CACHE / (token+'.studio.png')
    tmp = core.CACHE / (token+'.resegment.png')
    try:
        began = time.monotonic()
        geometry = segment_feet(segmenter, im, feet, tmp, core.check, core.state["timings"])
        core.state['timings']['segment'] = round((time.monotonic()-began)*1000)
        if separate:
            geometry['mask_version'] = 'studio-' + geometry['mask_version']
        for key in ('white','rosy','gloss','beauty'):
            result.pop(key,None)
        result.update(geometry)
        evaluated = row['stage'] != 'detected'
        if evaluated:
            result.update(apply_surface_metrics(im, feet, None))
        encoded = json.dumps(result,ensure_ascii=False,separators=(',',':'))
        if evaluated and row['stage']:
            geometry['feet'] = [{k:v for k,v in f.items() if k not in
                                 ('wear','parts','view','white','rosy','gloss','beauty')} for f in feet]
        detection = json.dumps(geometry,ensure_ascii=False,separators=(',',':'))
        core.check()
        write_start = time.monotonic()
        with core.db() as db:
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT token,stamp,analysis FROM images WHERE active=1 AND id=?',
                                 (row['id'],)).fetchone()
            if (not current or current['token'] != token or current['stamp'] != row['stamp']
                    or current['analysis'] != row['analysis'] or core.stamp(path) != row['stamp']):
                raise ValueError('图片或分析结果已变化，请刷新')
            if row['stage']:
                changed = db.execute("""UPDATE studio_work SET detection=?,evaluation=?,updated=?
                    WHERE image_id=? AND token=? AND stage=? AND detection IS ? AND evaluation IS ?""",
                    (detection,encoded if evaluated else None,time.time(),row['id'],token,
                     row['stage'],row['detection'],row['evaluation']))
                if not changed.rowcount:
                    raise ValueError('图库记录已变化，请刷新')
            if evaluated:
                db.execute('UPDATE images SET analysis=?,version=? WHERE id=?',
                           (encoded,core.VERSION,row['id']))
            elif not separate and row['analysis'] and row['version'] == core.VERSION:
                # Keep the ordinary gallery's classification when the two stages share geometry.
                old = json.loads(row['analysis'])
                if [f['box'] for f in old.get('feet',[])] == [f['box'] for f in feet]:
                    combined = []
                    for previous, fresh in zip(old['feet'], feet):
                        for k in ('white','rosy','gloss','beauty','surfaces','mask_box'):
                            previous.pop(k,None)
                        previous.update(fresh)
                        combined.append(previous)
                    old.update(geometry, feet=combined)
                    for k in ('white','rosy','gloss','beauty'):
                        old.pop(k,None)
                    old.update(apply_surface_metrics(im,combined,None))
                    db.execute('UPDATE images SET analysis=? WHERE id=?',(json.dumps(old), row['id']))
            if geometry['pixels']:
                tmp.replace(output)
            else:
                output.unlink(missing_ok=True)
        core.state['timings']['write'] = round((time.monotonic()-write_start)*1000)
    finally:
        tmp.unlink(missing_ok=True)


def run(core, query, targets):
    try:
        import accelerator
        from vision import Analyzer
        load_start = time.monotonic()
        with core.model_lock:
            accelerator.BACKEND = core.engine['mode']
            pipeline = sys.modules.get('studio_pipeline')
            if pipeline:
                pipeline._release_classifier()
            if core.analyzer is None:
                core.analyzer = Analyzer(warm_pose=False)
                core.analyzer.enrich = bool(pipeline)
            elif 'classify' in vars(core.analyzer):
                core.analyzer.unload('classify')
            core.check()
            segmenter = core.analyzer.segment
            core.engine.update(status='就绪')
        core.state.update(phase='仅重新分割', timings=dict(load=round((time.monotonic()-load_start)*1000)))
        started = time.monotonic()
        for index,(image_id, token) in enumerate(targets,1):
            core.check()
            core.state.update(total=index)
            with core.db() as db:
                row = db.execute(query+' WHERE i.active=1 AND i.id=? AND i.token=?',(image_id,token)).fetchone()
            try:
                if not row:
                    raise ValueError('记录已变更，请刷新')
                refresh(core,segmenter,row)
                core.publish(image_id)
            except InterruptedError:
                raise
            except Exception as exc:
                core.failure(Path(row['path']).name if row else str(image_id), exc)
            core.state.update(done=index, seconds=round((time.monotonic()-started)/index,2))
        core.state.update(phase='重新分割完成' + (' · 有失败项' if core.state['errors'] else ''))
    except InterruptedError:
        core.state.update(phase='已停止')
    except Exception as exc:
        core.failure('重新分割',exc)
        core.state.update(phase='重新分割失败')
    finally:
        core.state.update(running=False,paused=False)
