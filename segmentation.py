"""SlimSAM candidate selection and native-resolution measurements."""
import time
import cv2
import numpy as np
from PIL import Image


def clean(mask, refine):
    # Remove small islands. Only enclosed voids qualify for filling.
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    areas = stats[:, 4]
    if n <= 1:
        return mask
    size = areas[1:].max()
    keep = areas >= max(2, size * (.025 if refine else .008))
    keep[0] = False
    out = keep[labels].astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(1 - out)
    fill = stats[:, 4] <= max(2, size * (.003 if refine else .001))
    fill[0] = False
    for edge in (labels[0], labels[-1], labels[:, 0], labels[:, -1]):
        fill[edge] = False
    out[fill[labels]] = 1
    if refine:
        sigma = float(np.clip(np.sqrt(size) / 300, .6, 2.5))
        out = (cv2.GaussianBlur(out.astype(np.float32), (0, 0), sigma) >= .5).astype(np.uint8)
    return out


class Segmenter:
    def __init__(self):
        from vision import model, accelerator, MODELS
        has_gpu_encoder = (MODELS/'vision_encoder.onnx').exists()
        if accelerator.BACKEND != 'cpu' and has_gpu_encoder:
            accelerator.providers.pop('vision_encoder_quantized', None)
            accelerator.warnings.pop('vision_encoder_quantized', None)
            self.encode = model('vision_encoder')
        else:
            self.encode = model('vision_encoder_quantized')
            if accelerator.BACKEND != 'cpu' and not has_gpu_encoder:
                accelerator.warnings['vision_encoder_quantized'] = (
                    '缺少 GPU 模型文件 models/vision_encoder.onnx，精细分割已降级为 CPU 量化版'
                )
        self.decode = model('prompt_encoder_mask_decoder')

    def __call__(self, im, feet, check=lambda: None):
        from vision import prep
        boxes = np.float32([f['box'] for f in feet])
        pad = (boxes[:, 2:] - boxes[:, :2]).max(axis=0) * .36
        origin = np.maximum(0, boxes[:, :2].min(axis=0) - pad).astype(int)
        end = np.minimum(im.size, boxes[:, 2:].max(axis=0) + pad).astype(int)
        span = end - origin
        if min(span) <= 0:
            raise ValueError('无效的分割区域')
        wh = np.maximum(1, np.rint(span * (1024 / max(span))).astype(int))
        w, h = wh
        scale = wh / span
        crop = im.crop((*origin, *end)).resize((w, h))
        pv = np.zeros((1, 3, 1024, 1024), np.float32)
        pv[:, :, :h, :w] = prep(crop, [.485,.456,.406], [.229,.224,.225])
        check()
        emb, pos = self.encode.run(None, {'pixel_values': pv})
        for foot, box in zip(feet, boxes):
            check()
            lo, hi = (box.reshape(2, 2) - origin) * scale
            size = hi - lo
            if min(size) < 4:
                foot.update(seg_quality=0, seg_retried=False)
                yield None
                continue
            center = (lo + hi) / 2
            def at(u, v):
                return lo + size * (u, v)
            keys = {}
            for i, (x, y, conf) in enumerate(foot.get('keypoints') or []):
                p = (np.array([x, y]) - origin) * scale
                if conf >= .35 and (p >= 0).all() and (p < wh).all():
                    keys[i] = (p, min(1., conf))
            toes = [keys[i] for i in (1, 2) if i in keys]
            heel = keys.get(3, keys.get(0))
            axis = None
            if toes and heel:
                tip = np.average([p for p, c in toes], axis=0, weights=[c for p, c in toes])
                axis = tip - heel[0]
                center = heel[0] + .5 * axis
            anchors = [(center, 1.)] + [(p * .85 + center * .15, c) for p, c in keys.values()]
            negatives = [at(-.18,.5), at(1.18,.5), at(.5,-.18), at(.5,1.18)]
            shin = None
            if 0 in keys and 3 in keys and axis is not None:
                ankle = keys[0][0]
                direction = ankle - keys[3][0]
                if np.linalg.norm(direction) > .07 * max(size):
                    unit = direction / np.linalg.norm(direction)
                    if np.dot(unit, axis) < .45 * np.linalg.norm(axis):
                        shin = ankle + .20 * max(size) * unit
                        negatives.insert(0, shin)
            negatives = [p for p in negatives if (p >= 0).all() and (p < wh).all()
                         and all(np.linalg.norm((p-a)/size) > .12 for a, _ in anchors)]
            bounds = np.maximum(1, (wh + 3) // 4)
            bw, bh = bounds
            yy, xx = np.mgrid[:bh, :bw] * 4 + 2
            u, v = (xx - lo[0]) / size[0], (yy - lo[1]) / size[1]
            inside = (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)
            middle = ((u-.5)**2 + (v-.5)**2 < .18**2)
            target = max(1, inside.sum())
            def quality(logits, score):
                z = logits[:bh, :bw]
                mask = (z > 0).astype(np.uint8)
                area = int(mask.sum())
                if area < 4:
                    return 0.
                hit = mask[inside].sum() / area
                fill = mask[inside].sum() / target
                def covered(p):
                    x, y = (p / 4).astype(int)
                    return float(mask[max(0,y-1):y+2, max(0,x-1):x+2].max())
                coverage = sum(covered(p)*c for p,c in anchors) / sum(c for _,c in anchors)
                if not keys:
                    coverage = .45 * coverage + .55 * mask[middle].sum() / max(1, middle.sum())
                bg = hit * (1 - sum(covered(p) for p in negatives) / max(1, len(negatives)))
                stable = (z > .8).sum() / max(1, (z > -.8).sum())
                contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
                length = sum(cv2.arcLength(c, True) for c in contours)
                smooth = min(1., 5 * np.sqrt(area) / max(1, length))
                connected = cv2.connectedComponentsWithStats(mask)[2][1:, 4].max() / area
                plausible = np.clip(min(fill / .18, (1.02-fill) / .16), 0, 1)
                q = (30*coverage + 20*np.clip(score,0,1) + 20*stable + 10*smooth
                     + 10*bg + 5*plausible + 5*connected)
                # A confident SAM background prediction cannot pass on stability alone.
                if coverage < .23 or hit < .32 or fill < .045 or fill > .985:
                    q = min(q, 39)
                elif coverage < .55 or hit < .58 or connected < .68:
                    q = min(q, 64)
                return float(q)

            best, chosen = -1., None
            for retry in (False, True):
                grid = [( .5,.5),(.38,.38),(.62,.62),(.38,.62),(.62,.38)]
                groups = [[at(*p)] for p in grid]
                if keys:
                    ordered = [a for a,c in sorted(anchors[1:], key=lambda pair:-pair[1])]
                    groups[:3] = [[center], [center, *ordered[:3]], [center, *ordered[-2:]]]
                if retry:
                    groups = [[center, at(*p)] for p in ((.25,.5),(.75,.5),(.5,.25),(.5,.75))]
                    groups.append([a for a,c in anchors][:5])
                points, labels = [], []
                for positive in groups:
                    neg = negatives[:5-len(positive)]
                    pts = positive + neg
                    # Pad with a repeated valid point to keep the decoder's five-point shape.
                    points.append(pts + [positive[0]] * (5-len(pts)))
                    labels.append([1]*len(positive) + [0]*len(neg) + [1]*(5-len(pts)))
                check()
                scores, masks = self.decode.run(None, dict(input_points=np.float32([points]),
                    input_labels=np.int64([labels]), image_embeddings=emb, image_positional_embeddings=pos))
                for score, logits in zip(scores.flatten(), masks.reshape(-1,256,256)):
                    check()
                    q = quality(logits, score)
                    if q > best:
                        best, chosen = q, logits
                if not 40 <= best < 65:
                    break
            foot.update(seg_quality=max(0,int(best)), seg_retried=retry)
            if best < 40:
                yield None
                continue
            # Penalize spill progressively outside the detector, without cutting at its edges.
            z = chosen[:bh,:bw].astype(np.float32).copy()
            spill = np.hypot(np.maximum(abs(u-.5)-.55, 0), np.maximum(abs(v-.5)-.55, 0))
            z -= 55 * spill
            if shin is not None:
                distance = ((xx-ankle[0])*unit[0] + (yy-ankle[1])*unit[1]) / max(size)
                z -= 64 * np.maximum(0, distance-.07)
            low = clean((z > 0).astype(np.uint8), best < 85)
            z[(low == 0) & (z > 0)] = -1
            z[(low == 1) & (z <= 0)] = 1
            x,y,a,b = cv2.boundingRect(low)
            if not a or not b:
                foot['seg_quality'] = 0
                yield None
                continue
            left = np.maximum(0, np.array([x,y])-1)
            right = np.minimum(bounds, np.array([x+a,y+b])+1)
            start = origin + np.floor(left*4/scale).astype(int)
            stop = np.minimum(end, origin + np.ceil(right*4/scale).astype(int))
            local = z[left[1]:right[1], left[0]:right[0]]
            # Respect partial final stride at the right/bottom edge of the unpadded image.
            shape = np.maximum(1, np.rint((right-left)*4/scale).astype(int))
            dx, dy = np.minimum(end - start, shape)
            stop = start + np.array([dx, dy])
            foot['mask_box'] = [int(n) for n in (*start, *stop)]
            if max(dx, dy) > 640:
                s = 640.0 / max(dx, dy)
                ww, wh_work = max(1, int(round(dx * s))), max(1, int(round(dy * s)))
                small = clean((cv2.resize(local, (ww, wh_work)) > 0).astype(np.uint8), best < 85)
                yield (cv2.resize(small * 255, (int(dx), int(dy)), interpolation=cv2.INTER_LINEAR) >= 128).astype(np.uint8)
            else:
                mask = (cv2.resize(local, tuple(shape)) > 0).astype(np.uint8)
                yield clean(mask[:dy,:dx], best < 85)


_BIT_COUNTS = np.array([i.bit_count() for i in range(256)], dtype=np.uint8)


class PackedUnion:
    """One bit per pixel, high bit first, with each PNG row starting on a byte."""
    def __init__(self, size):
        self.size = size
        w, h = size
        self.rows = np.zeros((h, (w+7)//8), dtype=np.uint8)
        self.area = 0

    def add(self, box, mask, pixels):
        x,y,X,Y = box
        offset = x % 8
        # Operate on the touched bytes only. Zero padding keeps both neighbours intact.
        data = np.pad(mask, ((0,0),(offset,0))) if offset else mask
        bits = np.packbits(data, axis=1, bitorder='big')
        region = self.rows[y:Y, x//8:(X+7)//8]
        if self.area:
            pixels -= int(_BIT_COUNTS[region & bits].sum())
        region |= bits
        self.area += pixels

    def save(self, output):
        with Image.frombytes('1', self.size, self.rows.tobytes()) as binary:
            binary.save(output, format='PNG', compress_level=1)


def segment_feet(segmenter, im, feet, output, check=lambda: None, timings=None):
    from vision import sharpness
    from studio_scoring import surface_variants
    check()
    total_started = time.monotonic()
    union = PackedUnion(im.size)
    measured = 0.
    for f in feet:
        for k in ('white','rosy','gloss','beauty','mask_box','surfaces'):
            f.pop(k, None)
        f.update(pixels=None, sharp=None)
    for f, mask in zip(feet, segmenter(im, feet, check)):
        check()
        pixels = cv2.countNonZero(mask) if mask is not None else 0
        if pixels < 48:
            f['seg_quality'] = min(39, f['seg_quality'])
            f.pop('mask_box', None)
            continue
        began = time.monotonic()
        box = f['mask_box']
        union.add(box, mask, pixels)
        with im.crop(tuple(box)) as crop:
            rgb = np.asarray(crop)
        f.update(pixels=pixels, sharp=sharpness(rgb,mask))
        check()
        f['surfaces'] = surface_variants(rgb,mask)
        del rgb
        measured += time.monotonic() - began
    check()
    area = union.area
    began = time.monotonic()
    if area:
        union.save(output)
    png_ms = round((time.monotonic()-began)*1000)
    measure_ms = round(measured*1000)
    if timings is not None:
        total_ms = round((time.monotonic()-total_started)*1000)
        timings.update(
            seg_infer=max(0, total_ms - measure_ms - png_ms),
            measure=measure_ms,
            png=png_ms,
        )
    return dict(status='待确认' if all(f.get('uncertain') or not f['pixels'] for f in feet) else '已检出',
                feet=feet, pixels=area or None, percent=round(area*100/(im.width*im.height),4) if area else None,
                segmented=True, mask_version=str(time.time_ns()))
