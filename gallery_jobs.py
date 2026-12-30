"""Page previews are a separate cache. They never satisfy a segmentation request."""
import json
from pathlib import Path
import sys
import threading
import time

QUICK_VERSION = 'preview-1'


def quick_job(core, page):
    from quick_detector import detect_boxes
    elapsed = done = 0
    try:
        core.check()
        started = time.monotonic()
        analyzer = core.ensure_models(('fallback',))
        load_ms = round((time.monotonic()-started)*1000)
        core.state.update(phase='快速识别中')
        for index, image_id in enumerate(page,1):
            core.check()
            core.state.update(total=index)
            began = time.monotonic()
            with core.db() as db:
                row = db.execute('SELECT id,path,w,h,stamp,token FROM images WHERE id=? AND active=1',
                                 (image_id,)).fetchone()
            if not row:
                continue
            path = Path(row['path'])
            try:
                if path.is_symlink() or not path.resolve().is_relative_to(core.ROOT):
                    raise ValueError('图片已移出当前图库')
                if core.stamp(path)!=row['stamp']:
                    core.index(path)
                    core.publish(image_id)
                    continue
                boxes = detect_boxes(core,analyzer,row)
                core.check()
                result = dict(quick=True,segmented=False,feet=boxes,percent=None,pixels=None,
                              status=('未检出' if not boxes else '待确认' if all(f['uncertain'] for f in boxes) else '已检出'))
                write = time.monotonic()
                if core.stamp(path)!=row['stamp']:
                    raise ValueError('原图已变化，请刷新图库')
                with core.db() as db:
                    db.execute("""INSERT OR REPLACE INTO quick_boxes(image_id,token,version,result)
                                SELECT id,token,?,? FROM images WHERE id=? AND active=1 AND token=?""",
                               (QUICK_VERSION,json.dumps(result,ensure_ascii=False),image_id,row['token']))
                done += 1
                elapsed += time.monotonic()-began
                core.state.update(done=done,seconds=round(elapsed/done,2),
                                  timings=dict(load=load_ms,detect=round((write-began)*1000),
                                               write=round((time.monotonic()-write)*1000)))
                core.publish(image_id)
            except InterruptedError:
                raise
            except Exception as exc:
                core.failure(path.name,exc)
        core.check()
        core.state.update(phase='粗检完成' if not core.state['errors'] else '粗检部分失败')
    except InterruptedError:
        core.state.update(phase='已停止')
    except Exception as exc:
        core.failure('快速识别',exc)
        core.state.update(phase='粗检失败')
    finally:
        core.state.update(running=False,paused=False)


def start_fine(core,data):
    scope = data.get('scope')
    ids = [data.get('id')] if scope=='one' else data.get('ids')
    if scope not in ('one','page','all'):
        raise ValueError('未知任务范围')
    if scope!='all' and (not isinstance(ids,list) or not 1<=len(ids)<=120 or
                         any(type(i)!=int or i<1 for i in ids)):
        raise ValueError('请选择要精检的图片')
    pipeline = sys.modules.get('studio_pipeline')
    with core.lock:
        if data.get('root')!=str(core.ROOT):
            raise ValueError('图库已切换，请刷新')
        if core.state['running'] and core.state.get('stage')!='quick':
            raise ValueError('请先停止当前任务')
        if core.warming:
            raise ValueError('模型正在加载，请稍候')
        query = """SELECT i.id,i.path,i.token FROM images i WHERE i.active=1
                   AND (i.version IS NOT ? OR i.analysis IS NULL OR i.analysis='')"""
        args = [core.VERSION]
        if pipeline:
            query += """ AND NOT EXISTS (SELECT 1 FROM studio_work s WHERE s.image_id=i.id
                         AND s.token=i.token AND s.stage IN ('detected','evaluated'))"""
        if scope!='all':
            query += ' AND i.id IN ('+','.join('?' for _ in ids)+')'
            args.extend(ids)
        else:
            query += ' ORDER BY i.path'
        with core.db() as db:
            targets = [(r['id'],r['token']) for r in db.execute(query,args)
                       if Path(r['path']).is_relative_to(core.ROOT)]
        if not targets:
            raise ValueError('范围内没有待精检图片，已有蒙版可使用仅重新分割')
        if scope!='all':
            order={v:i for i,v in enumerate(ids)}
            targets.sort(key=lambda t:order[t[0]])
        # Automatic work may yield to a manual job; never interrupt another manual task.
        if core.state['running']:
            core.stop.set()
            core.pause.clear()
            core.worker.join()
        core.stop.clear()
        core.pause.clear()
        core.state.update(stage='fine',scope=scope,live_owner=None,running=True,paused=False,
                          errors=[],done=0,total=0,expected=len(targets),seconds=0,timings={},
                          phase='准备精细识别')
        with core.result_ready:
            core.result_ready.notify_all()
        core.worker=threading.Thread(target=run_fine,args=(core,pipeline,targets),daemon=True)
        core.worker.start()


def run_fine(core,pipeline,targets):
    try:
        started=time.monotonic()
        core.check()
        model=core.ensure_models(('fallback',))
        core.check()
        model=core.ensure_models(('pose',))
        core.check()
        model.checkpoint=core.check
        load_ms=round((time.monotonic()-started)*1000)
        elapsed=done=0
        for index,(image_id,token) in enumerate(targets,1):
            core.check()
            core.state.update(total=index,phase='精细识别与分割')
            with core.db() as db:
                row=db.execute("""SELECT i.path,i.stamp,q.result FROM images i
                    LEFT JOIN quick_boxes q ON q.image_id=i.id AND q.token=i.token AND q.version=?
                    WHERE i.id=? AND i.token=? AND i.active=1""",(QUICK_VERSION,image_id,token)).fetchone()
            if not row:
                continue
            path=Path(row['path'])
            tmp=core.CACHE/(token+'.fine.tmp.png')
            try:
                if path.is_symlink() or not path.resolve().is_relative_to(core.ROOT) or core.stamp(path)!=row['stamp']:
                    raise ValueError('原图已变化，请刷新图库')
                began=time.monotonic()
                hints=json.loads(row['result'])['feet'] if row['result'] else []
                result=model.analyze_path(path,tmp,core.read_image,fine_hints=hints)
                core.check()
                write=time.monotonic()
                if core.stamp(path)!=row['stamp']:
                    raise ValueError('精检期间原图已变化')
                encoded=json.dumps(result,ensure_ascii=False,separators=(',',':'))
                if result['pixels']:
                    tmp.replace(core.CACHE/(token+'.png'))
                if pipeline:
                    pipeline._upsert_detection(image_id,token,encoded,time.time())
                else:
                    with core.db() as db:
                        db.execute('UPDATE images SET analysis=?,version=? WHERE id=? AND token=?',
                                   (encoded,core.VERSION,image_id,token))
                done+=1
                elapsed+=time.monotonic()-began
                times=dict(model.timings)
                times.update(load=load_ms+times.get('load',0),write=round((time.monotonic()-write)*1000))
                core.state.update(done=done,seconds=round(elapsed/done,2),timings=times)
                core.publish(image_id)
            except InterruptedError:
                raise
            except Exception as exc:
                core.failure(path.name,exc)
            finally:
                tmp.unlink(missing_ok=True)
        core.check()
        core.state.update(phase='精检分割完成' if not core.state['errors'] else '精检部分失败')
    except InterruptedError:
        core.state.update(phase='已停止')
    except Exception as exc:
        core.failure('精细识别',exc)
        core.state.update(phase='精检失败')
    finally:
        core.state.update(running=False,paused=False)
        with core.result_ready:
            core.result_ready.notify_all()
