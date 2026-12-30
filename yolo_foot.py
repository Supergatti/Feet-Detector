"""One-class YOLOv8 foot detector, fixed ONNX input, no Torch at runtime."""
import cv2
import numpy as np
from accelerator import MODELS, Session

MODEL_PATH = MODELS/'footyolo_v8x_512.onnx'
SIZE = 512
QUICK_CONF = .50
FINE_CONF = .60
NMS_IOU = .45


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
