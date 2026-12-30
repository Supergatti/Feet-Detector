"""One-class YOLOv8 foot detector, fixed ONNX input, no Torch at runtime."""
import cv2
import numpy as np
from PIL import ImageOps
from accelerator import MODELS, Session

MODEL_PATH = MODELS/'footyolo_v8x_512.onnx'
SIZE = 512
QUICK_CONF = .50
FINE_CONF = .60
NMS_IOU = .45


def _iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    if not inter:
        return 0.0
    ua = (a[2] - a[0]) * (a[3] - a[1])
    ub = (b[2] - b[0]) * (b[3] - b[1])
    return inter / max(1, ua + ub - inter)


class FootYOLO:
    def __init__(self, backend=None, register=True):
        self.net = Session(MODEL_PATH, trt=True,
                           backend=backend, register=register)

    def infer(self, batch):
        pred = self.net.run(None, {'images': batch})[0]
        if pred.ndim != 3 or pred.shape[:2] != (1, 5):
            raise ValueError(f'脚部 YOLO 输出格式错误 {pred.shape}')
        return pred[0].T

    def warmup(self):
        pred = self.infer(np.zeros((1, 3, SIZE, SIZE), np.float32))
        if not len(pred) or not np.isfinite(pred).all():
            raise ValueError('YOLO 预热输出异常')

    def __call__(self, image, threshold=QUICK_CONF):
        scale = SIZE / max(image.size)
        w, h = [max(1, round(d*scale)) for d in image.size]
        left, top = (SIZE-w)//2, (SIZE-h)//2
        inp = np.full((SIZE, SIZE, 3), 114, np.uint8)
        inp[top:top+h, left:left+w] = cv2.resize(np.asarray(image), (w, h))
        batch = np.ascontiguousarray(inp.transpose(2, 0, 1)[None], dtype=np.float32)
        batch *= 1/255
        raw = self.infer(batch)
        hits = raw[(raw[:, 4] >= threshold) & np.isfinite(raw).all(axis=1)]
        if not len(hits):
            return []
        scale_xy = np.array([image.width/w, image.height/h])
        center = (hits[:, :2] - [left, top])*scale_xy
        half = hits[:, 2:4]*scale_xy*.5
        start = np.clip(center-half, 0, image.size)
        end = np.clip(center+half, 0, image.size)
        valid = (end-start).min(axis=1) >= 5
        if not valid.any():
            return []
        start, end, scores = start[valid], end[valid], hits[valid, 4]
        indices = cv2.dnn.NMSBoxes(np.column_stack((start, end-start)).tolist(),
                                   scores.tolist(), 0., NMS_IOU)
        return [(round(float(scores[i]), 4), np.rint(np.r_[start[i], end[i]]).astype(int).tolist())
                for i in np.asarray(indices, dtype=int).ravel()]

    def detect_tta(self, image, threshold=QUICK_CONF, flip=True, lower=True):
        """Multi-view FootYOLO on GPU (orig + horizontal flip + lower-half crop).

        Multi-view agreement boosts recall on perspective-distorted close-up soles
        and flags single-view background hallucinations. On CPU, runs a single pass.
        """
        if self.net.provider not in ('TensorRT', 'CUDA'):
            return [dict(score=s, box=b, views=1) for s, b in self(image, threshold)]
        W, H = image.size
        low_thresh = min(threshold, 0.35)
        raw = []
        for s, b in self(image, low_thresh):
            raw.append((s, b, 'orig'))
        if flip:
            mirrored = ImageOps.mirror(image)
            for s, b in self(mirrored, low_thresh):
                raw.append((s, [W - b[2], b[1], W - b[0], b[3]], 'flip'))
        if lower and H >= 240:
            y0 = int(H * 0.45)
            crop = image.crop((0, y0, W, H))
            for s, b in self(crop, max(threshold, 0.48)):
                raw.append((s, [b[0], b[1] + y0, b[2], b[3] + y0], 'lower'))
        if not raw:
            return []
        raw.sort(key=lambda item: -item[0])
        merged = []
        for s, b, view in raw:
            match = None
            for entry in merged:
                if _iou(entry['box'], b) >= NMS_IOU:
                    match = entry
                    break
            if match is None:
                merged.append(dict(score=s, box=b, _views={view}))
            else:
                match['_views'].add(view)
        single_min = max(threshold, 0.62)
        results = []
        for entry in merged:
            views = len(entry['_views'])
            if (views >= 2 and entry['score'] >= threshold) or (views == 1 and entry['score'] >= single_min):
                results.append(dict(score=entry['score'], box=entry['box'], views=views))
        return results
