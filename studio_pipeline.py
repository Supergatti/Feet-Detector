"""Atelier two-stage pipeline with GPU model rotation.

Stage 1 (detect, fast): YOLOX + RTMW pose keypoints locate foot boxes, then
    SlimSAM-77 (vision encoder + prompt/mask decoder) segments each foot and
    computes mask pixels, union area/percentage and per-foot sharpness.
    Large JPEGs are located on a reduced draft first.  Only pose + SlimSAM
    models are resident on the GPU during this stage.

Stage 2 (evaluate, slower): moves the 4GB GPU to the CLIP classifier (full
    precision ONNX on CUDA when available; falls back to the original
    quantized CPU model), classifies wear/view/parts, applies the geometric
    rules and computes the CIE-Lab aesthetic scores + beauty composite from
    the masks saved in stage 1.  No pose/SlimSAM model is kept resident while
    CLIP runs.

The two stages take turns using the GPU ("轮番用 GPU") by unloading the
previous stage's cached sessions before the next stage loads its own.
Fast/segmented results live in ``studio_work`` so they never leak into the
classic Codex UI until a full evaluation is written back to images.analysis.
"""
from __future__ import annotations

import gc
import json
import threading
import time
from pathlib import Path

from PIL import Image

import app as core

DETECT_KEYS = ('box', 'source', 'score', 'partial', 'angle', 'side', 'full', 'uncertain')
AESTHETIC_KEYS = ('white', 'rosy', 'gloss', 'beauty')

_classifier = None
_DETECT_PROVIDERS = (
    'yolox', 'rtmw-dw-x-l', 'foot', 'vision_encoder', 'vision_encoder_sliced',
    'vision_encoder_quantized', 'prompt_encoder_mask_decoder',
)
_CLIP_PROVIDERS = (
    'vision_model', 'text_model', 'vision_model_quantized', 'text_model_quantized',
)


def _loads(text, default=None):
    if not text:
        return default
    try:
        return json.loads(text)
    except Exception:
        return default


def ensure_schema() -> None:
    with core.db() as c:
        c.execute('''CREATE TABLE IF NOT EXISTS studio_work (
            image_id INTEGER PRIMARY KEY,
            token TEXT NOT NULL,
            stage TEXT NOT NULL DEFAULT 'detected',
            detection TEXT,
            evaluation TEXT,
            manual TEXT,
            updated REAL,
            detected_at REAL,
            evaluated_at REAL
        )''')
        # Avoid decoding every saved mask record on every launch.
        if c.execute("SELECT 1 FROM settings WHERE key='studio_segmented_migration_1'").fetchone():
            return
        # Migration from the earlier "box-only detect" stage: those rows never
        # produced a mask, so drop them and let the new detect+segment stage
        # pick the images up again.
        rows = c.execute("SELECT image_id, detection FROM studio_work WHERE stage='detected'").fetchall()
        for row in rows:
            det = _loads(row['detection'], {}) or {}
            if not det.get('segmented'):
                c.execute('DELETE FROM studio_work WHERE image_id=? AND manual IS NULL', (row['image_id'],))
        c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES ('studio_segmented_migration_1','1')")


def get_work(image_id: int):
    with core.db() as c:
        return c.execute('SELECT * FROM studio_work WHERE image_id=?', (int(image_id),)).fetchone()


def get_works(ids=None) -> dict:
    """Return {image_id: row}. ids=None loads every work row."""
    with core.db() as c:
        if ids is None:
            rows = c.execute('SELECT * FROM studio_work').fetchall()
        else:
            clean = [int(x) for x in ids]
            rows = []
            for i in range(0, len(clean), 400):
                chunk = clean[i:i + 400]
                marks = ','.join('?' for _ in chunk)
                rows.extend(c.execute(f'SELECT * FROM studio_work WHERE image_id IN ({marks})', chunk).fetchall())
    return {int(r['image_id']): r for r in rows}


def basic_feet(feet) -> list:
    """Keep only the lightweight geometry fields of detected foot regions."""
    out = []
    for f in feet or []:
        if not isinstance(f, dict):
            continue
        box = f.get('box')
        if not (isinstance(box, (list, tuple)) and len(box) == 4):
            continue
        try:
            clean_box = [int(round(float(v))) for v in box]
            score = float(f.get('score') or 0)
        except (TypeError, ValueError):
            continue
        out.append({
            'box': clean_box,
            'keypoints': f.get('keypoints'),
            'source': f.get('source') or 'RTMW',
            'score': round(score, 3),
            'partial': bool(f.get('partial')),
            'angle': f.get('angle'),
            'side': bool(f.get('side')),
            'full': bool(f.get('full', True)),
            'uncertain': bool(f.get('uncertain')),
        })
    return out


def detail_feet(feet) -> list:
    """Clean geometry plus stage-1 segmentation fields (pixels / sharpness)."""
    out = []
    for f in feet or []:
        if not isinstance(f, dict):
            continue
        box = f.get('box')
        if not (isinstance(box, (list, tuple)) and len(box) == 4):
            continue
        try:
            clean_box = [int(round(float(v))) for v in box]
            score = float(f.get('score') or 0)
        except (TypeError, ValueError):
            continue
        item = {
            'box': clean_box,
            'keypoints': f.get('keypoints'),
            'source': f.get('source') or 'RTMW',
            'score': round(score, 3),
            'partial': bool(f.get('partial')),
            'angle': f.get('angle'),
            'side': bool(f.get('side')),
            'full': bool(f.get('full', True)),
            'uncertain': bool(f.get('uncertain')),
        }
        for extra in ('pixels', 'sharp', 'mask_box', 'seg_quality', 'seg_retried', 'surfaces'):
            if extra in f:
                item[extra] = f.get(extra)
        out.append(item)
    return out


# ── Stage 1: locate + segment ─────────────────────────────────
def _locate_feet(analyzer, path, full_w, full_h):
    """YOLOX + RTMW pose location, reproducing analyze_path's draft preview logic."""
    path = Path(path)
    with Image.open(path) as src:
        exif = src.getexif()
        oriented = src.size[::-1] if exif.get(274) in (5, 6, 7, 8) else src.size
        full_w = int(full_w or oriented[0])
        full_h = int(full_h or oriented[1])
        if src.format in ('JPEG', 'MPO') and min(src.size) >= 2200:
            src.draft('RGB', (1000, 1000))
        preview = core.decoded_rgb(src)
    found = analyzer.locate(preview)
    if not found:
        return [], None
    feet = basic_feet(found)
    if not feet:
        return [], None
    sx = full_w / max(1, preview.width)
    sy = full_h / max(1, preview.height)
    for f in feet:
        x, y, X, Y = f['box']
        if f.get('keypoints'):
            f['keypoints'] = [[x*sx,y*sy,c] for x,y,c in f['keypoints']]
        f['box'] = [
            max(0, min(full_w, int(round(x * sx)))),
            max(0, min(full_h, int(round(y * sy)))),
            max(0, min(full_w, int(round(X * sx)))),
            max(0, min(full_h, int(round(Y * sy)))),
        ]
    return feet, preview if preview.size == (full_w,full_h) else None


def detect_and_segment(analyzer, path, full_w, full_h, token) -> dict:
    """Stage 1: locate feet and run SlimSAM segmentation only.

    Per-foot sharpness is computed here from each mask (cheap OpenCV work);
    surface samples are cached per foot for later scoring without CLIP.
    """
    core.check()
    if 'pose' not in vars(analyzer):
        before = time.monotonic()
        _ = analyzer.pose
        core.state.setdefault('timings',{}).setdefault('load',0)
        core.state['timings']['load'] += round((time.monotonic()-before)*1000)
        core.check()
    started = time.monotonic()
    feet, im = _locate_feet(analyzer, path, full_w, full_h)
    core.check()
    core.state['timings'] = dict(load=core.state.get('timings',{}).get('load',0),
                                  detect=round((time.monotonic()-started)*1000))
    if not feet:
        return {'status': '未检出', 'feet': [], 'segmented': True, 'pixels': 0, 'percent': 0}
    read_start = time.monotonic()
    if im is None:
        im = core.read_rgb(path)
    core.state['timings']['decode'] = round((time.monotonic()-read_start)*1000)
    w, h = im.size
    for f in feet:
        x, y, X, Y = f['box']
        f['box'] = [max(0, min(w, x)), max(0, min(h, y)), max(0, min(w, X)), max(0, min(h, Y))]
    core.check()
    began = time.monotonic()
    segmenter = analyzer.segment
    core.check()
    core.state['timings']['load'] += round((time.monotonic()-began)*1000)
    began = time.monotonic()
    from segmentation import segment_feet
    result = segment_feet(segmenter, im, feet, core.CACHE / (token + '.new.png'),
                          core.check, core.state['timings'])
    core.state['timings']['segment'] = round((time.monotonic()-began)*1000)
    core.check()
    return result


# ── Stage 2: classify + score ─────────────────────────────────
def _classify_and_score(classifier, path, token, detection) -> dict:
    """Stage 2: CLIP wear/view/parts classification + Lab aesthetics (no segmentation)."""
    feet = detail_feet(detection.get('feet') or [])
    if not feet:
        return {'status': '未检出', 'feet': [], 'pixels': 0, 'percent': 0}
    from studio_scoring import apply_surface_metrics
    started = time.monotonic()
    im = core.read_rgb(path)
    core.state['timings'] = dict(load=core.state.get('timings',{}).get('load',0),
                                  decode=round((time.monotonic()-started)*1000))
    started = time.monotonic()
    w, h = im.size
    for f in feet:
        x, y, X, Y = f['box']
        f['box'] = [max(0, min(w, x)), max(0, min(h, y)), max(0, min(w, X)), max(0, min(h, Y))]
    for f in feet:
        core.check()
        f.update(classifier(im, f['box']))
        core.check()
        if f.get('side'):
            f['view'] = '侧面'
            f['parts'] = [p for p in f.get('parts', []) if p not in ('脚底', '脚背')]
        if f.get('full') is False or (f.get('uncertain') and f.get('source') == 'DETR'):
            f['parts'] = []
            f['view'] = '不确定'
        if f.get('sharp') is None or (f.get('uncertain') and f.get('source') == 'DETR'):
            f['wear'] = '不确定'
    union_mask = None
    if detection.get('pixels') and any('seg_quality' not in f for f in feet):
        mask_file = core.CACHE / (token + '.png')
        if mask_file.is_file():
            try:
                with Image.open(mask_file) as m_im:
                    import numpy as np
                    union_mask = np.asarray(m_im.convert('L')) > 0
            except Exception:
                union_mask = None
    scores = apply_surface_metrics(im, feet, union_mask)
    core.state['timings']['classify'] = round((time.monotonic()-started)*1000)
    status = '待确认' if all(f.get('uncertain') or f.get('seg_quality',100)<40 for f in feet) else '已检出'
    result = {
        'status': status,
        'feet': feet,
        'pixels': detection.get('pixels'),
        'percent': detection.get('percent'),
        'mask_version': detection.get('mask_version'),
    }
    result.update(scores)
    return result


# ── GPU model rotation ─────────────────────────────────────────
def _clear_providers(names) -> None:
    import accelerator
    for name in names:
        accelerator.providers.pop(name, None)


def _release_classifier() -> None:
    global _classifier
    if _classifier is not None:
        _classifier = None
        _clear_providers(_CLIP_PROVIDERS)
        gc.collect()


def _unload_detect_models(analyzer) -> None:
    if analyzer is not None:
        unload = getattr(analyzer, 'unload', None)
        if callable(unload):
            unload('pose', 'fallback', 'segment', 'classify')
        else:
            for name in ('pose', 'fallback', 'segment', 'classify'):
                try:
                    delattr(analyzer, name)
                except AttributeError:
                    pass
    _clear_providers(_DETECT_PROVIDERS + _CLIP_PROVIDERS)
    gc.collect()


def _prepare_detect():
    """Release CLIP, make sure pose + SlimSAM can load for stage 1."""
    _release_classifier()
    existing = core.analyzer
    if existing is not None and 'classify' in vars(existing):
        existing.unload('classify')
    analyzer = core.get_analyzer()
    analyzer.checkpoint = core.check
    _clear_providers(_CLIP_PROVIDERS)
    return analyzer


def _get_classifier():
    global _classifier
    if _classifier is None:
        import accelerator
        import vision
        accelerator.BACKEND = core.engine['mode']
        core.engine['status'] = '加载分类模型'
        try:
            _classifier = vision.Classifier()
        except Exception:
            core.engine['status'] = '加载失败'
            raise
        core.engine['status'] = '就绪'
    return _classifier


def _prepare_evaluate():
    """Release pose/SlimSAM before CLIP loads on the 4GB GPU."""
    analyzer = core.analyzer
    if analyzer is not None and any(k in vars(analyzer) for k in ('pose','fallback','segment','classify')):
        _unload_detect_models(analyzer)
    core.check()
    return _get_classifier()


# ── Work table helpers ─────────────────────────────────────────
def _upsert_detection(row_id, token, detection_json, now) -> None:
    with core.db() as c:
        c.execute('''INSERT INTO studio_work(image_id, token, stage, detection, evaluation, updated, detected_at)
                     VALUES (?, ?, 'detected', ?, NULL, ?, ?)
                     ON CONFLICT(image_id) DO UPDATE SET
                       token=excluded.token,
                       stage='detected',
                       detection=excluded.detection,
                       evaluation=NULL,
                       updated=excluded.updated,
                       detected_at=excluded.detected_at''',
                  (row_id, token, detection_json, now, now))


def _upsert_evaluation(row_id, token, detection_json, evaluation_json, now) -> None:
    with core.db() as c:
        # Evaluation commits the studio result to both galleries.
        data = json.loads(evaluation_json)
        if str(data.get('mask_version','')).startswith('studio-'):
            version = data['mask_version'][7:]
            if data.get('pixels'):
                import shutil
                shutil.copyfile(core.CACHE / (token+'.studio.png'), core.CACHE / (token+'.new.png'))
                (core.CACHE / (token+'.new.png')).replace(core.CACHE / (token+'.png'))
            else:
                (core.CACHE / (token+'.png')).unlink(missing_ok=True)
            data['mask_version'] = version
            evaluation_json = json.dumps(data,ensure_ascii=False,separators=(',',':'))
            detection = json.loads(detection_json)
            detection['mask_version'] = version
            detection_json = json.dumps(detection,ensure_ascii=False,separators=(',',':'))
        c.execute('UPDATE images SET analysis=?, version=? WHERE id=? AND token=?',
                  (evaluation_json, core.VERSION, row_id, token))
        c.execute('''INSERT INTO studio_work(image_id, token, stage, detection, evaluation, updated, detected_at, evaluated_at)
                     VALUES (?, ?, 'evaluated', ?, ?, ?, ?, ?)
                     ON CONFLICT(image_id) DO UPDATE SET
                       token=excluded.token,
                       stage='evaluated',
                       detection=excluded.detection,
                       evaluation=excluded.evaluation,
                       updated=excluded.updated,
                       detected_at=excluded.detected_at,
                       evaluated_at=excluded.evaluated_at''',
                  (row_id, token, detection_json, evaluation_json, now, now, now))


def _row_by_id(row_id):
    with core.db() as c:
        return c.execute('SELECT * FROM images WHERE id=? AND active=1', (row_id,)).fetchone()


def has_evaluation(row, work) -> bool:
    token_ok = bool(work and work['token'] == row['token'])
    if token_ok and work['stage'] == 'detected':
        return False
    if token_ok and work['stage'] == 'evaluated' and work['evaluation']:
        return True
    return bool(row['analysis'] and row['version'] == core.VERSION)


def _stage_of(row, work):
    token_ok = bool(work and work['token'] == row['token'])
    if token_ok and work['stage'] in ('detected', 'evaluated'):
        return work['stage'], True
    if row['analysis'] and row['version'] == core.VERSION:
        return 'evaluated', False
    return 'idle', False


def _detect_needed(row, work) -> bool:
    stage, token_ok = _stage_of(row, work)
    if token_ok:
        return False
    return stage == 'idle'


def _eval_needed(row, work) -> bool:
    stage, token_ok = _stage_of(row, work)
    if token_ok and stage == 'evaluated' and work['evaluation']:
        return False
    if token_ok and stage == 'detected':
        det = _loads(work['detection'], {}) or {}
        return bool(det.get('feet'))
    if stage == 'evaluated':
        analysis = _loads(row['analysis'], {}) or {}
        feet = analysis.get('feet') or []
        if not feet:
            return False
        if token_ok and work and work['manual']:
            return False
        if any(analysis.get(k) is not None for k in AESTHETIC_KEYS):
            return False
        return True
    return False


def _targets(stage,scope,ids,image_id,force):
    """Scan the active library once, retaining only ids for a batch."""
    selected = [image_id] if scope=='one' else ids
    args = () if scope=='all' else tuple(selected)
    join = ''
    fields = 'i.id,i.path'
    unconditional = force or scope=='one'
    if not unconditional:
        join = ' LEFT JOIN studio_work w ON w.image_id=i.id AND w.token=i.token'
        fields += ',i.token,i.version,w.stage'
        if stage=='detect':
            fields += ",(i.analysis IS NOT NULL AND i.analysis!='') AS analysis"
        else:
            fields += """,w.manual,(w.evaluation IS NOT NULL AND w.evaluation!='') AS evaluation,
                        CASE WHEN w.stage='detected' THEN w.detection END AS detection,
                        CASE WHEN w.stage IS NULL OR (w.stage='evaluated' AND
                            (w.evaluation IS NULL OR w.evaluation='')) THEN i.analysis END AS analysis"""
    query = f'SELECT {fields} FROM images i{join} WHERE i.active=1'
    if args:
        query += ' AND i.id IN ('+','.join('?' for _ in args)+')'
    else:
        query += ' ORDER BY i.path'
    result = []
    needed = _detect_needed if stage=='detect' else _eval_needed
    with core.db() as c:
        for row in c.execute(query,args):
            if not unconditional and not needed(row,row if row['stage'] else None):
                continue
            if Path(row['path']).is_relative_to(core.ROOT):
                result.append(row['id'])
    if args:
        order = {k:n for n,k in enumerate(args)}
        result.sort(key=order.get)
    return result


def start(stage: str, scope: str = 'page', ids=None, image_id=None, force: bool = False):
    """Start a background job. Returns (started, error_message)."""
    if stage not in ('detect', 'evaluate'):
        raise ValueError('未知任务类型')
    if scope not in ('page', 'all', 'one'):
        raise ValueError('未知任务范围')
    if scope == 'page':
        if (not isinstance(ids, list) or not (1 <= len(ids) <= 120)
                or any(type(k) is not int or k < 1 for k in ids) or len(set(ids)) != len(ids)):
            raise ValueError('本页图片数量应在 1 到 120 张之间')
    if scope == 'one':
        if image_id is None and isinstance(ids, list) and len(ids) == 1:
            image_id = ids[0]
        if type(image_id) is not int or image_id < 1:
            raise ValueError('图片编号无效')
    with core.lock:
        if core.state.get('running'):
            return False, '已有检测或评价任务正在运行'
        targets = _targets(stage,scope,ids,image_id,force)
        if not targets:
            return False, '没有待检测的图片' if stage == 'detect' else '没有待评价的图片'
        core.pause.clear()
        core.stop.clear()
        core.state.update(
            scope=scope, running=True, paused=False, stage=stage, live_owner=None, timings={},
            phase='准备检测与分割' if stage == 'detect' else '准备评价',
            done=0, total=0, expected=len(targets), errors=[], seconds=0,
        )
        thread = threading.Thread(target=_run, args=(stage, tuple(targets)), daemon=True, name='studio-' + stage)
        core.worker = thread
        thread.start()
        return True, None


def _run(stage: str, ids) -> None:
    label = '检测分割' if stage == 'detect' else '评价'
    done = 0
    elapsed = 0.0
    try:
        if stage == 'detect':
            core.state.update(phase='加载姿态与分割模型')
            core.check()
            load_start = time.monotonic()
            analyzer = _prepare_detect()
            core.state['timings'] = dict(load=round((time.monotonic()-load_start)*1000))
            core.check()
            classifier = None
            core.state.update(phase='检测分割中')
        else:
            classifier = None
            analyzer = None
            core.state.update(phase='准备评价',timings={})

        for index, row_id in enumerate(ids):
            core.check()
            core.state['total'] = index + 1
            row = _row_by_id(row_id)
            if not row:
                continue
            path = Path(row['path'])
            try:
                if not path.resolve().is_relative_to(core.ROOT) or path.is_symlink():
                    raise ValueError('文件路径已变化')
                if core.stamp(path) != row['stamp']:
                    core.index(path)
                    core.publish(row_id)
                    row = _row_by_id(row_id)
                    if not row:
                        continue
                token = row['token']
                if stage == 'detect':
                    core.state.update(phase='检测分割中')
                    began = time.monotonic()
                    result = detect_and_segment(analyzer, path, row['w'], row['h'], token)
                    core.check()
                    write_start = time.monotonic()
                    if core.stamp(path) != row['stamp']:
                        raise ValueError('检测期间原图已变化，请刷新图库')
                    new_mask = core.CACHE / (token + '.new.png')
                    if result.get('pixels') and new_mask.is_file():
                        new_mask.replace(core.CACHE / (token + '.png'))
                    else:
                        for p in (new_mask, core.CACHE / (token + '.png')):
                            try:
                                p.unlink()
                            except FileNotFoundError:
                                pass
                    det_json = json.dumps(result, ensure_ascii=False, separators=(',', ':'))
                    _upsert_detection(row_id, token, det_json, time.time())
                    core.state['timings']['write'] = round((time.monotonic()-write_start)*1000)
                    elapsed += time.monotonic() - began
                    done += 1
                    core.state.update(done=done, seconds=round(elapsed / done, 2))
                    core.publish(row_id)
                    continue

                # ── evaluate stage (classify + score only) ─────────
                work = get_work(row_id)
                det = None
                token_ok = bool(work and work['token'] == token)
                if token_ok and work['stage'] == 'evaluated' and work['evaluation']:
                    previous = _loads(work['evaluation'], {}) or {}
                    det = {
                        'status': previous.get('status', '未检出'),
                        'feet': detail_feet(previous.get('feet') or []),
                        'segmented': True,
                        'pixels': previous.get('pixels'),
                        'percent': previous.get('percent'),
                        'mask_version': previous.get('mask_version'),
                    }
                elif token_ok and work['stage'] in ('detected', 'evaluated') and work['detection']:
                    candidate = _loads(work['detection'], None)
                    if candidate is not None and candidate.get('segmented'):
                        det = candidate
                if det is None and (not token_ok or work['stage']=='evaluated') and row['analysis'] and row['version'] == core.VERSION:
                    analysis = _loads(row['analysis'], {}) or {}
                    det = {
                        'status': analysis.get('status', '未检出'),
                        'feet': detail_feet(analysis.get('feet') or []),
                        'pixels': analysis.get('pixels'),
                        'percent': analysis.get('percent'),
                        'mask_version': analysis.get('mask_version'),
                    }
                if det is None:
                    # Evaluating a never-segmented image: run stage 1 first, rotating GPU models.
                    core.state.update(phase='加载姿态与分割模型')
                    classifier = None
                    analyzer = _prepare_detect()
                    core.state.update(phase='检测分割中')
                    began = time.monotonic()
                    det = detect_and_segment(analyzer, path, row['w'], row['h'], token)
                    new_mask = core.CACHE / (token + '.new.png')
                    if det.get('pixels') and new_mask.is_file():
                        new_mask.replace(core.CACHE / (token + '.png'))
                    else:
                        for p in (new_mask, core.CACHE / (token + '.png')):
                            try:
                                p.unlink()
                            except FileNotFoundError:
                                pass
                    det_json = json.dumps(det, ensure_ascii=False, separators=(',', ':'))
                    _upsert_detection(row_id, token, det_json, time.time())
                    core.publish(row_id)
                    elapsed += time.monotonic() - began
                    analyzer = None

                if det.get('feet'):
                    core.check()
                    if classifier is None:
                        core.state.update(phase='加载分类模型')
                        started = time.monotonic()
                        classifier = _prepare_evaluate()
                        core.state['timings'] = dict(load=round((time.monotonic()-started)*1000))
                    core.check()
                    core.state.update(phase='评价中')
                    before = core.stamp(path)
                    began = time.monotonic()
                    result = _classify_and_score(classifier, path, token, det)
                    core.check()
                    write_start = time.monotonic()
                    if core.stamp(path) != before:
                        raise ValueError('评价期间原图已变化，请刷新图库')
                    det_basic = {
                        'status': result.get('status', det.get('status', '已检出')),
                        'feet': detail_feet(result.get('feet') or []),
                        'segmented': True,
                        'pixels': result.get('pixels'),
                        'percent': result.get('percent'),
                        'mask_version': result.get('mask_version'),
                    }
                    det_json = json.dumps(det_basic, ensure_ascii=False, separators=(',', ':'))
                    eval_json = json.dumps(result, ensure_ascii=False, separators=(',', ':'))
                    _upsert_evaluation(row_id, token, det_json, eval_json, time.time())
                    core.state['timings']['write'] = round((time.monotonic()-write_start)*1000)
                    elapsed += time.monotonic() - began
                    done += 1
                    core.state.update(done=done, seconds=round(elapsed / done, 2))
                    core.publish(row_id)
                else:
                    # No foot found: nothing to classify/score; close item out.
                    result = {'status': '未检出', 'feet': [], 'pixels': 0, 'percent': 0}
                    det_basic = {'status': '未检出', 'feet': [], 'segmented': True, 'pixels': 0, 'percent': 0}
                    det_json = json.dumps(det_basic, ensure_ascii=False, separators=(',', ':'))
                    eval_json = json.dumps(result, ensure_ascii=False, separators=(',', ':'))
                    try:
                        (core.CACHE / (token + '.png')).unlink()
                    except FileNotFoundError:
                        pass
                    _upsert_evaluation(row_id, token, det_json, eval_json, time.time())
                    core.publish(row_id)
                    done += 1
                    core.state.update(done=done)
            except InterruptedError:
                raise
            except Exception as e:  # keep going with the next photo
                core.failure(path.name, e)
        if done:
            core.state.update(phase=label + '完成' + (' · 部分失败' if core.state.get('errors') else ''))
        else:
            core.state.update(phase=('没有待' + label + '图片') if not core.state.get('errors') else '失败')
    except InterruptedError:
        core.state.update(phase='已停止')
    except Exception as e:
        core.failure(label, e)
        core.state.update(phase='失败')
    finally:
        core.state.update(running=False, paused=False)
        with core.result_ready:
            core.result_ready.notify_all()
