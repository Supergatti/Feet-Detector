"""One-time CPU export. Does not run when starting a gallery."""
import hashlib
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
MODELS = ROOT/'models'
SHA256 = '9f39f32ab83b43002ca466605603b6c6dcff124ecfb23dab1c74c36ecb95cb4b'


def main(size=512):
    source = MODELS/'foot-yolov8x-v20.pt'
    with source.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != SHA256:
            raise ValueError('Unexpected foot model hash')
    sys.path[:0] = [str(ROOT/'local_lib'), str(ROOT/'data'/'yolo-tools')]
    os.environ['YOLO_CONFIG_DIR'] = str(ROOT/'data'/'yolo-tools')
    os.environ['YOLO_OFFLINE'] = 'true'
    import torch
    from torch import nn
    from ultralytics.nn.tasks import DetectionModel
    from ultralytics.nn.modules import Concat, Conv, C2f, SPPF, Detect, DFL, Bottleneck
    from ultralytics.utils import IterableSimpleNamespace
    from ultralytics.utils.tal import TaskAlignedAssigner
    from ultralytics.utils.loss import BboxLoss, v8DetectionLoss
    allowed = [DetectionModel, Concat, Conv, C2f, SPPF, Detect, DFL, Bottleneck,
               IterableSimpleNamespace, TaskAlignedAssigner, BboxLoss, v8DetectionLoss,
               nn.BatchNorm2d, nn.Conv2d, nn.ModuleList, nn.SiLU, nn.Sequential,
               nn.BCEWithLogitsLoss, nn.MaxPool2d, nn.Upsample]
    with torch.serialization.safe_globals(allowed):
        ckpt = torch.load(source, map_location='cpu', weights_only=True)
    model = (ckpt.get('ema') or ckpt['model']).float().eval()
    if model.names != {0:'foot'}:
        raise ValueError('Expected one foot class')
    model.fuse(verbose=False)
    head = model.model[-1]
    head.export, head.format, head.dynamic = True, 'onnx', False
    head.shape = None
    output = MODELS/f'footyolo_v8x_{size}.onnx'
    tmp = output.with_suffix('.tmp.onnx')
    with torch.no_grad():
        torch.onnx.export(model, torch.zeros(1,3,size,size), tmp, opset_version=17,
                          input_names=['images'], output_names=['boxes'], dynamo=False)
    tmp.replace(output)


if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--size',type=int,choices=(320,512),default=512)
    main(parser.parse_args().size)
