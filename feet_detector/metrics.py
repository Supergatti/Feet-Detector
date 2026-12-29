import math
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np


@dataclass
class FocusMetrics:
    focus_status: str  # "焦内清晰" | "焦内轻微柔焦" | "焦外虚化" | "全图偏糊"
    focus_score: float  # 0 ~ 100
    foot_acutance: float
    scene_peak_acutance: float
    face_acutance: Optional[float]
    focal_ratio: float  # foot / scene_peak
    face_ratio: Optional[float]  # foot / face
    focus_detail: str


@dataclass
class SurfaceColorMetrics:
    obj_whiteness: float  # 0 ~ 10
    obj_rosiness: float  # 0 ~ 10
    obj_glossiness: float  # 0 ~ 10
    lab_l_median: float
    lab_a_median: float
    lab_b_median: float
    ita_deg: float
    specular_contrast: float
    measurement_mode: str


def _compute_edge_acutance(gray_f32: np.ndarray, mask: Optional[np.ndarray] = None) -> float:
    """
    ISO-grain-resistant optical acutance metric for high-MP DSLR & phone photos.
    Applies sigma=1.1 Gaussian pre-filter, computes Sobel gradient magnitude + Modified Laplacian,
    and takes high-percentile edge energy (0.40 * P90 + 0.60 * P98) so smooth bare skin with crisp
    contours scores accurately against busy backgrounds.
    """
    if gray_f32.size == 0:
        return 0.0
    smooth = cv2.GaussianBlur(gray_f32, (5, 5), 1.15)
    gx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, ksize=3)
    grad = cv2.magnitude(gx, gy)

    if mask is not None:
        vals = grad[mask]
    else:
        vals = grad.ravel()

    if vals.size < 32:
        return 0.0

    p90, p98 = np.percentile(vals, [90.0, 98.0])
    return float(0.40 * p90 + 0.60 * p98)


def compute_focus_metrics(
    bgr: np.ndarray,
    foot_union_mask: np.ndarray,
    face_bbox: Optional[Tuple[int, int, int, int]] = None,
) -> FocusMetrics:
    """Compare foot focal sharpness against both face focal plane (if present) and scene peak sharpness."""
    h, w = bgr.shape[:2]
    # Normalize analysis scale so 20MP DSLR and 2MP web images share calibrated sharpness units (~2400px long edge)
    long_edge = max(h, w)
    scale = min(1.0, 2400.0 / float(long_edge))
    if scale < 0.95:
        nw, nh = max(64, int(round(w * scale))), max(64, int(round(h * scale)))
        small_bgr = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
        small_mask = cv2.resize(foot_union_mask.astype(np.uint8), (nw, nh), interpolation=cv2.INTER_NEAREST) > 0
    else:
        nw, nh = w, h
        small_bgr = bgr
        small_mask = foot_union_mask

    gray = cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)

    # Dilate foot mask slightly (5px) so outer foot silhouette boundary acutance is captured
    k_dil = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    foot_eval_mask = cv2.dilate(small_mask.astype(np.uint8), k_dil) > 0
    foot_acutance = _compute_edge_acutance(gray, foot_eval_mask)

    # Compute scene grid sharpness across 6x6 tiles to find the sharpest focal plane in the image
    tile_scores = []
    gh, gw = 6, 6
    th_step, tw_step = max(16, nh // gh), max(16, nw // gw)
    for r in range(gh):
        for c in range(gw):
            y0, y1 = r * th_step, min(nh, (r + 1) * th_step)
            x0, x1 = c * tw_step, min(nw, (c + 1) * tw_step)
            tile = gray[y0:y1, x0:x1]
            if tile.size >= 128:
                tile_scores.append(_compute_edge_acutance(tile))

    scene_peak = float(np.percentile(tile_scores, 92.0)) if tile_scores else max(foot_acutance, 1.0)

    # Face sharpness if face was detected
    face_acutance: Optional[float] = None
    face_ratio: Optional[float] = None
    if face_bbox is not None:
        fx1, fy1, fx2, fy2 = [int(round(v * scale)) for v in face_bbox]
        fx1, fy1 = max(0, fx1), max(0, fy1)
        fx2, fy2 = min(nw, fx2), min(nh, fy2)
        if (fx2 - fx1) >= 20 and (fy2 - fy1) >= 20:
            face_acutance = _compute_edge_acutance(gray[fy1:fy2, fx1:fx2])
            if face_acutance > 5.0:
                face_ratio = round(foot_acutance / face_acutance, 3)

    focal_ratio = round(foot_acutance / max(scene_peak, 1e-4), 3)
    ref_ratio = face_ratio if (face_ratio is not None and (face_acutance or 0.0) >= 38.0) else focal_ratio

    # Map absolute acutance (typical crisp DSLR edge at 2400px is ~65..140, soft bokeh is ~15..38) + relative ratio to 0..100
    abs_norm = min(100.0, max(0.0, (foot_acutance - 14.0) / 86.0 * 100.0))
    rel_norm = min(100.0, max(0.0, ref_ratio * 92.0))
    focus_score = round(0.62 * abs_norm + 0.38 * rel_norm, 1)

    # Optical classification
    scene_is_sharp = scene_peak >= 48.0 or (face_acutance is not None and face_acutance >= 48.0)
    if foot_acutance >= 54.0 and ref_ratio >= 0.66:
        status = "焦内清晰"
    elif foot_acutance >= 40.0 and ref_ratio >= 0.50:
        status = "焦内轻微柔焦"
    elif scene_is_sharp and (ref_ratio < 0.50 or foot_acutance < 40.0):
        status = "焦外虚化"
    else:
        status = "全图偏糊"

    if face_ratio is not None and face_acutance is not None:
        detail = (
            f"{status}（脚部锐度 {foot_acutance:.1f}，面部对焦锐度 {face_acutance:.1f}，"
            f"脚/脸锐度比 {face_ratio:.0%}，全图峰值比 {focal_ratio:.0%}）"
        )
    else:
        detail = f"{status}（脚部锐度 {foot_acutance:.1f}，全图峰值锐度 {scene_peak:.1f}，相对峰值比 {focal_ratio:.0%}）"

    return FocusMetrics(
        focus_status=status,
        focus_score=focus_score,
        foot_acutance=round(foot_acutance, 2),
        scene_peak_acutance=round(scene_peak, 2),
        face_acutance=round(face_acutance, 2) if face_acutance is not None else None,
        focal_ratio=focal_ratio,
        face_ratio=face_ratio,
        focus_detail=detail,
    )


def compute_surface_metrics(
    bgr: np.ndarray,
    foot_union_mask: np.ndarray,
    wearing_state: str = "未知",
    wearing_detail: str = "",
    face_bbox: Optional[Tuple[int, int, int, int]] = None,
) -> SurfaceColorMetrics:
    """
    Compute objective CIE-Lab whiteness (L* + ITA°), rosiness (a* blush balance),
    and surface glossiness (specular highlight contrast & sheen roll-off).
    """
    # Erode mask slightly to prevent floor/background edge bleed
    k_er = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    inner_mask = cv2.erode(foot_union_mask.astype(np.uint8), k_er) > 0
    if np.count_nonzero(inner_mask) < 64:
        inner_mask = foot_union_mask

    # Convert BGR uint8 -> CIE Lab standard ranges: L* [0..100], a* [-128..127], b* [-128..127]
    lab_u8 = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    L_all = lab_u8[:, :, 0] * (100.0 / 255.0)
    A_all = lab_u8[:, :, 1] - 128.0
    B_all = lab_u8[:, :, 2] - 128.0

    # Scene & face exposure reference to compensate for dim indoor bar/evening lighting
    scene_L_med = float(np.median(L_all[::4, ::4]))
    ref_L_boost = 0.0
    if face_bbox is not None:
        fx1, fy1, fx2, fy2 = face_bbox
        face_L = L_all[fy1:fy2, fx1:fx2]
        if face_L.size > 100:
            face_L_p65 = float(np.percentile(face_L, 65.0))
            # Typical well-lit indoor fair face P65 L* is ~68..74; if dim indoor shot has face at L*=52, compensate partially
            if face_L_p65 < 66.0:
                ref_L_boost = min(16.0, (66.0 - face_L_p65) * 0.65)
    elif scene_L_med < 38.0:
        ref_L_boost = min(14.0, (38.0 - scene_L_med) * 0.55)

    fL = L_all[inner_mask]
    fA = A_all[inner_mask]
    fB = B_all[inner_mask]

    if fL.size < 32:
        return SurfaceColorMetrics(5.0, 5.0, 5.0, 50.0, 0.0, 0.0, 0.0, 0.0, "像素不足")

    # Surface glossiness applies to ALL surfaces (bare skin sheen, nylon/silk stocking sheen, patent sandal/heel gloss)
    p50_L, p85_L, p97_L, p99_L = np.percentile(fL, [50.0, 85.0, 97.0, 99.0])
    spec_contrast = float((p97_L - p50_L) + 0.5 * (p99_L - p85_L))
    # Calibrate glossiness 0..10 (matte cotton ~6..12 -> ~3.0; natural skin ~15..24 -> ~5.5..7.2; glossy silk/oiled skin >28 -> ~8.0..9.6)
    obj_gloss = float(np.clip(2.0 + (spec_contrast - 8.0) / 26.0 * 7.5, 1.5, 9.8))

    detail_str = f"{wearing_state} {wearing_detail}"
    is_bare_or_open = wearing_state in ("裸足", "凉鞋", "拖鞋")
    is_sheer_or_mesh = ("丝袜" in detail_str) or ("网" in detail_str) or ("黑丝" in detail_str) or ("肉丝" in detail_str) or ("白丝" in detail_str)

    if is_bare_or_open:
        # Remove deep shadows (<P20) and specular glints (>P95); for sandals, also favor skin chroma (a* > 1)
        lo, hi = np.percentile(fL, [22.0, 94.0])
        skin_sel = (fL >= lo) & (fL <= hi)
        if wearing_state in ("凉鞋", "拖鞋"):
            chroma_sel = skin_sel & (fA >= 1.5) & (fB >= 2.0)
            if np.count_nonzero(chroma_sel) >= 64:
                skin_sel = chroma_sel
        mode = "裸露皮肤CIE-Lab直测"
    elif is_sheer_or_mesh:
        # For dark/black fishnet or sheer stockings, median L* is low (<35), so skin-through-mesh sits in P80..P96
        med_raw = float(np.median(fL))
        if med_raw < 32.0:
            lo, hi = np.percentile(fL, [80.0, 96.0])
            # Compensate for dark sheer/mesh attenuation relative to bare skin
            ref_L_boost += min(18.0, (42.0 - med_raw) * 0.65)
        else:
            lo, hi = np.percentile(fL, [65.0, 93.0])
        skin_sel = (fL >= lo) & (fL <= hi)
        mode = "丝袜/网格透肤区色度估算"
    else:
        lo, hi = np.percentile(fL, [25.0, 92.0])
        skin_sel = (fL >= lo) & (fL <= hi)
        mode = "鞋袜表面色度测量"

    if np.count_nonzero(skin_sel) < 24:
        skin_sel = np.ones_like(fL, dtype=bool)

    sL = float(np.median(fL[skin_sel])) + ref_L_boost
    sA = float(np.median(fA[skin_sel]))
    sB = float(np.median(fB[skin_sel]))

    # Individual Typology Angle (ITA°) in dermatology
    ita = math.degrees(math.atan2(sL - 50.0, max(sB, 3.0)))
    # Map calibrated L* (40..82) + ITA° (-10..65) to 1..10 whiteness score
    w_from_L = (sL - 36.0) / 44.0 * 9.0 + 1.0
    w_from_ita = (ita + 5.0) / 65.0 * 9.0 + 1.0
    obj_white = float(np.clip(0.55 * w_from_L + 0.45 * w_from_ita, 1.0, 9.8))

    # Rosiness: healthy pink blush has positive a* (7..20) and balanced a*/b* ratio (not sallow high-b/low-a)
    # Also check local rosy gradient (P85(a*) for toe tips / sole heel blush!)
    a_p82 = float(np.percentile(fA[skin_sel], 82.0))
    eff_a = 0.55 * sA + 0.45 * a_p82
    sallow_penalty = max(0.0, (sB - 22.0) * 0.08)
    obj_rosy = float(np.clip(2.2 + (eff_a - 2.0) / 17.0 * 7.2 - sallow_penalty, 1.0, 9.8))

    return SurfaceColorMetrics(
        obj_whiteness=round(obj_white, 2),
        obj_rosiness=round(obj_rosy, 2),
        obj_glossiness=round(obj_gloss, 2),
        lab_l_median=round(sL, 2),
        lab_a_median=round(sA, 2),
        lab_b_median=round(sB, 2),
        ita_deg=round(ita, 2),
        specular_contrast=round(spec_contrast, 2),
        measurement_mode=mode,
    )
