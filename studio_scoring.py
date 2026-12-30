"""Heuristic CIE-Lab aesthetic scores shared by the studio stages.

These are *heuristics* computed with OpenCV, not learned model outputs:
  white  - Lab L* median + ITA (Individual Typology Angle)
  rosy   - Lab a* channel (redness)
  gloss  - high-percentile L* contrast (specular highlight)
  beauty - weighted blend of sharpness + the three surface scores + confidence
Manual overrides saved through /api/studio-score take precedence over these.
"""
from __future__ import annotations

import math
import cv2
import numpy as np


def compute_lab_surface_scores(rgb_crop, mask_u8, wear=""):
    return surface_variants(rgb_crop,mask_u8,(wear,))[0]


def surface_variants(rgb_crop, mask_u8, variants=("", "丝袜")):
    """Share erosion, Lab conversion and brightness percentiles between wear variants."""
    if rgb_crop.size < 120:
        return [{} for _ in variants]
    h, w = rgb_crop.shape[:2]
    if max(h, w) > 512:
        s = 512.0 / max(h, w)
        nw, nh = max(16, int(round(w * s))), max(16, int(round(h * s)))
        rgb_crop = cv2.resize(rgb_crop, (nw, nh), interpolation=cv2.INTER_AREA)
        if mask_u8 is not None and mask_u8.shape[:2] == (h, w):
            mask_u8 = cv2.resize(mask_u8.astype(np.uint8, copy=False), (nw, nh), interpolation=cv2.INTER_NEAREST)
    if mask_u8 is not None and mask_u8.shape[:2] == rgb_crop.shape[:2] and int(np.count_nonzero(mask_u8)) >= 48:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        eroded = cv2.erode(mask_u8.astype(np.uint8,copy=False), kernel)
        roi = eroded > 0 if int(np.count_nonzero(eroded)) >= 32 else (mask_u8 > 0)
    else:
        h, w = rgb_crop.shape[:2]
        roi = np.zeros((h, w), dtype=bool)
        roi[h // 5: 4 * h // 5, w // 5: 4 * w // 5] = True

    lab = cv2.cvtColor(rgb_crop, cv2.COLOR_RGB2LAB)[roi].astype(np.float32)
    if len(lab)<24:
        return [{} for _ in variants]
    fL = lab[:,0] * (100.0/255.0)
    fA = lab[:,1] - 128.0
    fB = lab[:,2] - 128.0
    p50,p85,p97,p99 = np.percentile(fL,[50.,85.,97.,99.])
    spec = float((p97 - p50) + 0.5 * (p99 - p85))
    gloss = float(np.clip(2.2 + (spec - 7.5) / 25.0 * 7.4, 1.5, 9.8))

    med_raw = float(p50)
    return [_score_variant(fL,fA,fB,med_raw,gloss,wear) for wear in variants]


def _score_variant(fL,fA,fB,med_raw,gloss,wear):
    if wear == "丝袜" and med_raw < 34.0:
        lo, hi = np.percentile(fL, [78.0, 96.0])
        boost = min(17.0, (42.0 - med_raw) * 0.62)
    elif wear in ("丝袜",):
        lo, hi = np.percentile(fL, [62.0, 94.0])
        boost = 4.0 if med_raw < 46.0 else 0.0
    else:
        lo, hi = np.percentile(fL, [22.0, 94.0])
        boost = 5.0 if med_raw < 38.0 else 0.0

    sel = (fL >= lo) & (fL <= hi)
    if int(np.count_nonzero(sel)) < 16:
        sel = np.ones_like(fL, dtype=bool)

    sL = float(np.median(fL[sel])) + boost
    sA = float(np.median(fA[sel]))
    sB = float(np.median(fB[sel]))
    ita = math.degrees(math.atan2(sL - 50.0, max(sB, 3.0)))

    w_score = float(np.clip(0.55 * ((sL - 35.0) / 44.0 * 9.0 + 1.0) + 0.45 * ((ita + 6.0) / 65.0 * 9.0 + 1.0), 1.2, 9.8))
    a_p82 = float(np.percentile(fA[sel], 82.0))
    eff_a = 0.55 * sA + 0.45 * a_p82
    r_score = float(np.clip(2.3 + (eff_a - 2.0) / 16.5 * 7.1 - max(0.0, (sB - 23.0) * 0.07), 1.2, 9.8))

    return {
        "white": round(w_score, 1),
        "rosy": round(r_score, 1),
        "gloss": round(gloss, 1),
    }


def apply_surface_metrics(rgb_full, feet: list, union_mask: np.ndarray | None) -> dict:
    """Add per-foot white/rosy/gloss/beauty and return top-level maxima.

    ``rgb_full`` is a PIL image or HxWx3 RGB array; ``union_mask`` is a boolean HxW array
    (or None when segmentation produced no mask).  Mirrors the original
    studio_server analyzer patch exactly.
    """
    whites, rosies, glosses, beauties = [], [], [], []
    is_array = isinstance(rgb_full,np.ndarray)
    height, width = rgb_full.shape[:2] if is_array else (rgb_full.height, rgb_full.width)
    for f in feet:
        if not isinstance(f, dict) or f.get("seg_quality",100) < 40:
            continue
        box = f.get("mask_box") or f.get("box")
        if not (isinstance(box, (list, tuple)) and len(box) == 4):
            continue
        x = max(0, int(box[0]))
        y = max(0, int(box[1]))
        X = min(width, int(box[2]))
        Y = min(height, int(box[3]))
        if X <= x or Y <= y:
            continue
        if "surfaces" in f:
            scores = f["surfaces"][int(f.get("wear") == "丝袜")]
        else:
            # Only legacy rows without stored measurements need pixels.
            crop = rgb_full[y:Y, x:X] if is_array else np.asarray(rgb_full.crop((x,y,X,Y)))
            sub_mask = union_mask[y:Y, x:X] if union_mask is not None else None
            scores = compute_lab_surface_scores(crop, sub_mask, f.get("wear", ""))
        if not scores:
            continue
        f.update(scores)
        sharp_norm = (f.get("sharp") or 52) / 10.0
        conf_bonus = 0.4 if not f.get("uncertain") else -0.3
        b_val = float(np.clip(
            0.32 * sharp_norm + 0.26 * scores["white"] + 0.20 * scores["rosy"] + 0.22 * scores["gloss"] + conf_bonus,
            1.5, 9.8,
        ))
        f["beauty"] = round(b_val, 1)
        whites.append(scores["white"])
        rosies.append(scores["rosy"])
        glosses.append(scores["gloss"])
        beauties.append(f["beauty"])
    if not beauties:
        return {}
    return {
        "white": round(max(whites), 1),
        "rosy": round(max(rosies), 1),
        "gloss": round(max(glosses), 1),
        "beauty": round(max(beauties), 1),
    }
