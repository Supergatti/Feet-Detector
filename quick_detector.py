"""Fuse independent foot boxes with confident pose evidence on the same preview."""
from vision import candidates, overlap, box_inside_person


def predict(analyzer, preview, check):
    direct = analyzer.detect_feet_tta(preview)
    check()
    with analyzer._pose_lock:
        poses, persons = analyzer.pose.detect(preview, check)
    has_person = bool(persons and any(s >= 0.45 for s, _ in persons))
    feet = []
    for entry in direct:
        score, box, views = entry['score'], entry['box'], entry.get('views', 1)
        if has_person and box_inside_person(box, persons) < 0.50:
            if not (views >= 2 and score >= 0.80):
                continue
        feet.append(dict(box=box, source='YOLOv8x', score=score,
                         uncertain=score < (0.58 if views >= 2 else 0.65), angle=None))
    for pose in candidates(preview, poses, lambda _: (), persons=persons):
        # Only add a foot supported by visible toe/heel evidence. Never mirror
        # the first foot or assume that the other foot is inside the image.
        box = pose['box']
        best = max(feet, key=lambda f: overlap(box, f['box']), default=None)
        if best and overlap(box, best['box']) > .5:
            if best['source'] == 'YOLOv8x':
                best.update(source='YOLOv8x + RTMW', angle=pose['angle'],
                            uncertain=best['uncertain'] and pose['uncertain'])
        elif pose['full'] and pose['score'] >= .55:
            feet.append(dict(box=box, source='RTMW', score=pose['score'],
                             angle=pose['angle'], uncertain=pose['uncertain']))
    return feet


def detect_boxes(core, analyzer, row):
    """Return JSON-safe boxes in EXIF-corrected full resolution coordinates."""
    cache = core.CACHE / (row['token']+'.jpg')
    try:
        preview = core.read_rgb(cache)
    except (OSError, ValueError):
        preview, _, _ = core.read_image(row['path'],thumbnail=True)
    with preview:
        core.check()
        predictions = predict(analyzer,preview,core.check)
        w,h = row['w'],row['h']
        sx,sy = w/preview.width,h/preview.height
    feet=[]
    for prediction in predictions:
        box = prediction['box']
        x,y,X,Y=[max(0,min(limit,round(float(v)*scale)))
                 for v,scale,limit in zip(box,(sx,sy,sx,sy),(w,h,w,h))]
        if X<=x or Y<=y:
            continue
        prediction.update(box=[x,y,X,Y],partial=min(x,y,w-X,h-Y)==0,
                          wear='待精检',view='待精检',parts=[],pixels=None,sharp=None)
        feet.append(prediction)
    return feet
