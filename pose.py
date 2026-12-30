from pathlib import Path
import cv2
import numpy as np
from accelerator import Session, MODELS

class Pose:
    def __init__(self, backend=None, register=True):
        def session(pattern):
            return Session(next(MODELS.glob(pattern)),trt=True,backend=backend,register=register)
        self.yolo = session('yolox*.onnx')
        self.rtm = session('rtmw*.onnx')

    def warmup(self):
        # A blank frame contains no people, so exercise the keypoint net directly.
        self.yolo.run(None, {'input':np.full((1,3,640,640),114,np.float32)})
        self.rtm.run(None, {'input':np.zeros((1,3,256,192),np.float32)})

    def detect(self, im, check=lambda: None):
        scale = 640 / max(im.size)
        img = np.asarray(im.resize(tuple(max(1,round(d*scale)) for d in im.size),reducing_gap=2.0))
        h,w = img.shape[:2]
        x = np.full((640,640,3),114,np.float32)
        x[:h,:w] = img[:,:,::-1]
        det,labels = self.yolo.run(None, {'input':x.transpose(2,0,1)[None]})
        check()
        poses = []
        persons = []
        for (x1,y1,x2,y2,s),label in zip(det[0],labels[0]):
            if label or s<.32: continue
            persons.append((round(float(s),3), [
                max(0, min(im.width, round(float(x1)/scale))),
                max(0, min(im.height, round(float(y1)/scale))),
                max(0, min(im.width, round(float(x2)/scale))),
                max(0, min(im.height, round(float(y2)/scale))),
            ]))
            k = 1.22*max((x2-x1)/192,(y2-y1)/256)
            left,top = (x1+x2)/2-96*k, (y1+y2)/2-128*k
            crop = cv2.warpAffine(img,np.float32([[k,0,left],[0,k,top]]),(192,256),flags=cv2.INTER_LINEAR|cv2.WARP_INVERSE_MAP)
            inp = (crop-np.float32([123.675,116.28,103.53]))/np.float32([58.395,57.12,57.375])
            check()
            a,b = self.rtm.run(None,{'input':inp.transpose(2,0,1)[None]})
            kp = np.stack([((a.argmax(-1)*k/2+left)/scale),((b.argmax(-1)*k/2+top)/scale),np.minimum(a.max(-1),b.max(-1))],axis=-1)[0]
            for ankle,toe in ((15,17),(16,20)):
                poses.append(kp[[ankle,toe,toe+1,toe+2]])
        return poses, persons

    def __call__(self, im, check=lambda: None):
        return self.detect(im, check)[0]
