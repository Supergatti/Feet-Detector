"""Local DETR inference. Input boxes and EXIF-corrected output share the same orientation."""
import os
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
MODELS = BASE / 'models'
sys.path.insert(0, str(BASE / 'local_lib'))
os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['USE_TF'] = '0'
os.environ['USE_FLAX'] = '0'
import torch
from transformers import DetrConfig, DetrForObjectDetection, DetrImageProcessor
from torchvision.ops import nms

torch.set_num_threads(min(6, os.cpu_count() or 2))


class Detector:
    def __init__(self):
        conf = DetrConfig.from_pretrained(MODELS, local_files_only=True)
        conf.use_pretrained_backbone = False
        self.net = DetrForObjectDetection.from_pretrained(MODELS, config=conf, local_files_only=True).eval()
        self.pre = DetrImageProcessor.from_pretrained(MODELS, local_files_only=True)

    @torch.inference_mode()
    def __call__(self, im):
        small = im.copy()
        small.thumbnail((1333, 1333))
        batch = self.pre(images=small, return_tensors='pt')
        pred = self.net(**batch)
        res = self.pre.post_process_object_detection(pred, threshold=0.12, target_sizes=[im.size[::-1]])[0]
        boxes, scores = res['boxes'], res['scores']
        boxes[:, ::2].clamp_(0, im.width)
        boxes[:, 1::2].clamp_(0, im.height)
        return [(round(scores[i].item(), 4), boxes[i].round().int().tolist())
                for i in nms(boxes, scores, 0.48)[:10] if min(boxes[i, 2:]-boxes[i, :2]) > 6]

if __name__=='__main__':
    class Network(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.net = Detector().net

        def forward(self, x):
            out = self.net(pixel_values=x)
            return out.logits, out.pred_boxes

    network = Network().eval()
    torch.onnx.export(network,torch.zeros(1,3,512,768),str(MODELS/'foot.onnx'),
                      opset_version=17,input_names=['pixels'],output_names=['logits','boxes'],
                      dynamic_axes={'pixels':{2:'h',3:'w'}})
