"""DETR fallback using the locally exported dynamic-shape ONNX graph."""
from accelerator import Session, MODELS
import numpy as np
import cv2
from PIL import Image

class Detector:
    def __init__(self):
        self.net=Session(MODELS/'foot.onnx')

    def __call__(self,im,preview_only=False):
        scale=(min(640/min(im.size),800/max(im.size)) if preview_only
               else min(800/min(im.size),1333/max(im.size)))
        size=tuple(max(1,int(d*scale)) for d in im.size)
        rgb=np.asarray(im.resize(size,Image.Resampling.BILINEAR,reducing_gap=2.0),np.float32)
        x=(rgb/255-np.float32([.485,.456,.406]))/np.float32([.229,.224,.225])
        logits,raw=self.net.run(None,{'pixels':np.ascontiguousarray(x.transpose(2,0,1)[None])})
        scores=1/(1+np.exp(np.clip(logits[0,:,1]-logits[0,:,0],-80,80)))
        centers=raw[0,:,:2]
        half=raw[0,:,2:]*.5
        xy=np.clip(centers-half,0,1)*im.size
        end=np.clip(centers+half,0,1)*im.size
        boxes=np.column_stack((xy,end-xy))
        indices=cv2.dnn.NMSBoxes(boxes.tolist(),scores.tolist(),.12,.60 if preview_only else .48)
        return [(round(float(scores[i]),4),np.rint(np.r_[xy[i],end[i]]).astype(int).tolist())
                for i in np.asarray(indices,dtype=int).ravel()[:20 if preview_only else 10] if min(end[i]-xy[i])>(3 if preview_only else 6)]

