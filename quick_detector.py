"""Fast detector adapter. A replacement backend returns (confidence, xyxy) in preview pixels."""


def predict(analyzer, preview):
    # Use the resident local foot model directly. No person prerequisite, pose or masks.
    return analyzer.fallback(preview,preview_only=True)


def detect_boxes(core, analyzer, row):
    """Return JSON-safe boxes in EXIF-corrected full resolution coordinates."""
    cache = core.CACHE / (row['token']+'.jpg')
    try:
        preview = core.read_rgb(cache)
    except (OSError, ValueError):
        preview, _, _ = core.read_image(row['path'],thumbnail=True)
    with preview:
        core.check()
        predictions = predict(analyzer,preview)
        w,h = row['w'],row['h']
        sx,sy = w/preview.width,h/preview.height
    feet=[]
    for score,box in predictions:
        x,y,X,Y=[max(0,min(limit,round(float(v)*scale)))
                 for v,scale,limit in zip(box,(sx,sy,sx,sy),(w,h,w,h))]
        if X<=x or Y<=y:
            continue
        feet.append(dict(box=[x,y,X,Y],source='DETR',score=float(score),angle=None,
                         partial=min(x,y,w-X,h-Y)==0,uncertain=bool(score<.50),
                         wear='待精检',view='待精检',parts=[],pixels=None,sharp=None))
    return feet
