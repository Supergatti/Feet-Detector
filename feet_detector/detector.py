import math
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageOps


def load_image_bgr(path: str) -> Tuple[np.ndarray, int, int]:
    """Load image safely on Windows (supports Unicode paths & EXIF transpose)."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        rgb = np.array(im.convert("RGB"), dtype=np.uint8)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    h, w = bgr.shape[:2]
    return bgr, w, h


@dataclass
class FootCandidate:
    person_idx: int
    side: str  # "L", "R", or "M" (macro/VLM)
    tier: str  # "high", "candidate", "macro"
    max_score: float
    mean_score: float
    ankle_score: float
    keypoints: Dict[str, Tuple[float, float, float]]  # name -> (x, y, score)
    knee_pt: Optional[Tuple[float, float, float]] = None
    tibia_px: Optional[float] = None
    crop_bbox: Tuple[int, int, int, int] = (0, 0, 0, 0)  # (x1, y1, x2, y2) for VLM & SAM
    tight_bbox: Tuple[int, int, int, int] = (0, 0, 0, 0)
    mask_crop: Optional[np.ndarray] = None  # bool array matching crop_bbox
    pixel_area: int = 0
    geom_part_hint: str = ""
    geom_eu_size: Optional[float] = None
    geom_size_conf: str = "低(无参照)"


@dataclass
class ImageDetectionResult:
    width: int
    height: int
    person_count: int
    upper_body_present: bool
    face_bbox: Optional[Tuple[int, int, int, int]]
    candidates: List[FootCandidate] = field(default_factory=list)
    union_mask: Optional[np.ndarray] = None
    total_foot_pixels: int = 0
    max_foot_pixels: int = 0
    area_ratio_pct: float = 0.0


class FootDetectorSegmenter:
    """Stage 1: RTMW-X-L 133-Keypoint Foot Detector + Surgical SAM 2.1-Tiny Ankle-Cut Segmenter."""

    def __init__(
        self,
        device: str = "cuda",
        sam_weights: str = "sam2.1_t.pt",
        enable_pose: bool = True,
        enable_sam: bool = True,
    ):
        self.device = device
        self.wb = None
        self.sam = None

        if enable_pose:
            from rtmlib import Wholebody

            self.wb = Wholebody(
                to_openpose=False,
                mode="performance",
                backend="onnxruntime",
                device=device,
            )
        if enable_sam:
            from ultralytics import SAM

            self.sam = SAM(sam_weights)

    def unload_gpu(self) -> None:
        """Release PyTorch SAM cache when switching to 4-bit VLM on 4GB GPUs if needed."""
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def detect_candidates(
        self,
        bgr: np.ndarray,
        include_bystanders: bool = False,
    ) -> ImageDetectionResult:
        h, w = bgr.shape[:2]
        kpts, scores = self.wb(bgr)
        person_count = len(scores)

        # Evaluate person areas to identify main subject vs tiny background bystanders
        person_areas: List[float] = []
        for i in range(person_count):
            valid_b = scores[i, :23] > 2.4
            if np.any(valid_b):
                pts = kpts[i, :23][valid_b]
                area = float((np.max(pts[:, 0]) - np.min(pts[:, 0])) * (np.max(pts[:, 1]) - np.min(pts[:, 1])))
            else:
                area = 0.0
            person_areas.append(area)

        max_p_area = max(person_areas) if person_areas else 0.0
        upper_body_present = False
        best_face_bbox: Optional[Tuple[int, int, int, int]] = None
        best_face_area = 0.0

        candidates: List[FootCandidate] = []

        for i in range(person_count):
            if not include_bystanders and max_p_area > 0 and person_areas[i] < 0.12 * max_p_area:
                continue

            # Check upper body confidence (nose 0..shoulders 5,6..hips 11,12)
            ub_scores = scores[i, [0, 1, 2, 5, 6]]
            if float(np.max(ub_scores)) > 3.5:
                upper_body_present = True

            # Extract face bbox from COCO-WholeBody face keypoints (23..90)
            face_scs = scores[i, 23:91]
            face_pts = kpts[i, 23:91]
            valid_face = face_scs > 2.8
            if np.count_nonzero(valid_face) >= 10:
                fp = face_pts[valid_face]
                fx1, fy1 = int(max(0, np.min(fp[:, 0]))), int(max(0, np.min(fp[:, 1])))
                fx2, fy2 = int(min(w, np.max(fp[:, 0]))), int(min(h, np.max(fp[:, 1])))
                f_area = (fx2 - fx1) * (fy2 - fy1)
                if f_area > best_face_area and (fx2 - fx1) > 24 and (fy2 - fy1) > 24:
                    best_face_area = f_area
                    best_face_bbox = (fx1, fy1, fx2, fy2)

            # Inspect Left and Right foot keypoints
            side_specs = [
                ("L", [15, 17, 18, 19], ["ankle", "big_toe", "small_toe", "heel"], 13),
                ("R", [16, 20, 21, 22], ["ankle", "big_toe", "small_toe", "heel"], 14),
            ]
            for side, idxs, names, knee_idx in side_specs:
                cand = self._evaluate_foot_side(
                    person_idx=i,
                    side=side,
                    pts=kpts[i, idxs],
                    scs=scores[i, idxs],
                    names=names,
                    knee_pt=kpts[i, knee_idx],
                    knee_sc=float(scores[i, knee_idx]),
                    w=w,
                    h=h,
                )
                if cand is not None:
                    candidates.append(cand)

        # Fallback 1: Direct full-image RTMW pose if YOLOX missed a leg/foot close-up
        if not candidates and not upper_body_present:
            dk, ds = self.wb.pose_model(bgr, bboxes=[[0, 0, w, h]])
            if len(ds) > 0:
                if float(np.max(ds[0, [0, 1, 2, 5, 6]])) > 3.8:
                    upper_body_present = True
                for side, idxs, names, knee_idx in [
                    ("L", [15, 17, 18, 19], ["ankle", "big_toe", "small_toe", "heel"], 13),
                    ("R", [16, 20, 21, 22], ["ankle", "big_toe", "small_toe", "heel"], 14),
                ]:
                    cand = self._evaluate_foot_side(
                        person_idx=0,
                        side=side,
                        pts=dk[0, idxs],
                        scs=ds[0, idxs],
                        names=names,
                        knee_pt=dk[0, knee_idx],
                        knee_sc=float(ds[0, knee_idx]),
                        w=w,
                        h=h,
                    )
                    if cand is not None:
                        candidates.append(cand)

        # Fallback 2: Pure macro foot close-up (e.g., toes only, no body/face detected)
        if not candidates and not upper_body_present:
            candidates.append(
                FootCandidate(
                    person_idx=-1,
                    side="M",
                    tier="macro",
                    max_score=0.0,
                    mean_score=0.0,
                    ankle_score=0.0,
                    keypoints={},
                    crop_bbox=(0, 0, w, h),
                )
            )

        # Deduplicate overlapping L/R candidates that collapsed onto the exact same pixel box
        candidates = self._deduplicate_candidates(candidates)

        return ImageDetectionResult(
            width=w,
            height=h,
            person_count=person_count,
            upper_body_present=upper_body_present,
            face_bbox=best_face_bbox,
            candidates=candidates,
        )

    def _evaluate_foot_side(
        self,
        person_idx: int,
        side: str,
        pts: np.ndarray,
        scs: np.ndarray,
        names: List[str],
        knee_pt: np.ndarray,
        knee_sc: float,
        w: int,
        h: int,
    ) -> Optional[FootCandidate]:
        margin = 4.0
        in_b = (
            (pts[:, 0] >= margin)
            & (pts[:, 0] <= w - margin)
            & (pts[:, 1] >= margin)
            & (pts[:, 1] <= h - margin)
        )
        eff_scs = scs * in_b
        toe_heel_scs = eff_scs[1:]  # big_toe, small_toe, heel
        max_th = float(np.max(toe_heel_scs))
        mean_th = float(np.mean(toe_heel_scs))
        high_cnt = int(np.count_nonzero(toe_heel_scs >= 3.3))

        if max_th < 2.65:
            return None

        if max_th >= 4.2 or (high_cnt >= 2 and mean_th >= 3.45):
            tier = "high"
        else:
            tier = "candidate"

        valid_mask = eff_scs >= 2.2
        if int(np.count_nonzero(valid_mask)) < 2:
            # Require at least 2 valid points (e.g. ankle + heel, or big_toe + small_toe)
            return None

        valid_pts = pts[valid_mask]
        x1, y1 = float(np.min(valid_pts[:, 0])), float(np.min(valid_pts[:, 1]))
        x2, y2 = float(np.max(valid_pts[:, 0])), float(np.max(valid_pts[:, 1]))

        # Reject limb-cutoff border artifacts: if all valid keypoints are squashed into the outer 6.5% border strip
        # (e.g., mid-thigh or mid-calf cut off by bottom frame edge where SimCC clamps weak heel peaks at y ~ H)
        in_bottom_strip = y1 > h * 0.935
        in_top_strip = y2 < h * 0.065
        in_right_strip = x1 > w * 0.935
        in_left_strip = x2 < w * 0.065
        strong_toes = int(np.count_nonzero(toe_heel_scs[:2] >= 4.0))
        if (in_bottom_strip or in_top_strip or in_right_strip or in_left_strip) and strong_toes < 2:
            return None

        heel_ok = eff_scs[3] >= 3.5
        toes_ok = max(eff_scs[1], eff_scs[2]) >= 3.2
        is_partial_kpt = not (heel_ok and toes_ok)

        span = max(x2 - x1, y2 - y1, min(w, h) * (0.085 if is_partial_kpt else 0.05), 120.0)
        pad = span * (0.78 if is_partial_kpt else 0.56)
        cx1 = max(0, int(round(x1 - pad)))
        cy1 = max(0, int(round(y1 - pad)))
        cx2 = min(w, int(round(x2 + pad)))
        cy2 = min(h, int(round(y2 + pad)))
        if (cx2 - cx1) < 40 or (cy2 - cy1) < 40:
            return None

        kp_dict = {
            name: (float(pts[idx, 0]), float(pts[idx, 1]), float(eff_scs[idx]))
            for idx, name in enumerate(names)
        }
        knee_tuple = None
        tibia_px = None
        if knee_sc >= 2.5 and eff_scs[0] >= 2.5:
            knee_tuple = (float(knee_pt[0]), float(knee_pt[1]), knee_sc)
            tibia_px = float(np.linalg.norm(knee_pt - pts[0]))

        # Geometric hint for completeness, angle, and visible parts from 6 foot keypoints
        edge_pad = max(18.0, min(w, h) * 0.008)
        well_inside = (
            (pts[:, 0] >= edge_pad)
            & (pts[:, 0] <= w - edge_pad)
            & (pts[:, 1] >= edge_pad)
            & (pts[:, 1] <= h - edge_pad)
        )
        full_inside = bool(well_inside[3] and (well_inside[1] or well_inside[2]) and heel_ok and toes_ok)
        geom_angle = ""
        if heel_ok and eff_scs[1] >= 3.0 and eff_scs[2] >= 3.0:
            toe_mid = 0.5 * (pts[1] + pts[2])
            foot_len = float(np.linalg.norm(toe_mid - pts[3]))
            toe_spread = float(np.linalg.norm(pts[1] - pts[2]))
            if foot_len > 20.0:
                wl_ratio = toe_spread / foot_len
                if wl_ratio < 0.27:
                    geom_angle = "侧面"
                elif wl_ratio <= 0.62:
                    geom_angle = "斜侧"
                else:
                    geom_angle = "正面"

        if heel_ok and not toes_ok:
            geom_hint = "完整性=局部(脚趾超出画面边界，仅后脚跟与脚踝/后半脚背在画面内)"
        elif toes_ok and not heel_ok:
            geom_hint = "完整性=局部(后脚跟不在画面内，主要可见脚趾与前脚掌)"
        elif full_inside:
            ang_note = f"，关键点投影符合【{geom_angle}】视角" if geom_angle else ""
            geom_hint = f"完整性=完整(脚后跟至脚趾全部完整在画面内{ang_note})"
        else:
            geom_hint = "完整性=局部(靠近画面边缘)"

        # Anthropometric shoe size estimate
        eu_size, size_conf = self._estimate_shoe_size_geom(kp_dict, tibia_px)

        return FootCandidate(
            person_idx=person_idx,
            side=side,
            tier=tier,
            max_score=max_th,
            mean_score=mean_th,
            ankle_score=float(eff_scs[0]),
            keypoints=kp_dict,
            knee_pt=knee_tuple,
            tibia_px=tibia_px,
            crop_bbox=(cx1, cy1, cx2, cy2),
            geom_part_hint=geom_hint,
            geom_eu_size=eu_size,
            geom_size_conf=size_conf,
        )

    @staticmethod
    def _estimate_shoe_size_geom(
        kp: Dict[str, Tuple[float, float, float]],
        tibia_px: Optional[float],
    ) -> Tuple[Optional[float], str]:
        heel = kp.get("heel", (0.0, 0.0, 0.0))
        btoe = kp.get("big_toe", (0.0, 0.0, 0.0))
        stoe = kp.get("small_toe", (0.0, 0.0, 0.0))

        foot_len_px = 0.0
        if heel[2] >= 2.8 and (btoe[2] >= 2.8 or stoe[2] >= 2.8):
            if btoe[2] >= 2.8 and stoe[2] >= 2.8:
                toe_mid = np.array([(btoe[0] + stoe[0]) * 0.5, (btoe[1] + stoe[1]) * 0.5])
                d_big = float(np.linalg.norm(np.array(btoe[:2]) - np.array(heel[:2])))
                d_mid = float(np.linalg.norm(toe_mid - np.array(heel[:2])))
                foot_len_px = max(d_big, d_mid) * 1.08  # keypoint center to actual toe tip & heel back
            elif btoe[2] >= 2.8:
                foot_len_px = float(np.linalg.norm(np.array(btoe[:2]) - np.array(heel[:2]))) * 1.08
            else:
                foot_len_px = float(np.linalg.norm(np.array(stoe[:2]) - np.array(heel[:2]))) * 1.12

        if tibia_px is not None and tibia_px > 60.0 and foot_len_px > 25.0:
            ratio = foot_len_px / tibia_px
            # Typical human foot_length / tibia_length in side plane is ~0.60 - 0.68
            if 0.48 <= ratio <= 0.80:
                # Reference East Asian adult tibia ~36.2 cm
                est_cm = ratio * 36.2
                est_cm = max(21.5, min(27.5, est_cm))
                # CN/EU shoe size conversion: 23.0cm -> 36, 23.5cm -> 37, 24.0cm -> 38
                eu = round((est_cm * 2.0 - 10.0) * 2.0) / 2.0
                return float(max(34.5, min(44.0, eu))), "中(小腿与脚长比例推算)"
            elif ratio < 0.48:
                # Foreshortened along camera optical axis
                return None, "低(脚部朝向镜头透视缩短)"

        return None, "低(缺少小腿参照比例)"

    @staticmethod
    def _deduplicate_candidates(cands: List[FootCandidate]) -> List[FootCandidate]:
        if len(cands) <= 1:
            return cands
        ordered = sorted(cands, key=lambda c: c.max_score, reverse=True)
        kept: List[FootCandidate] = []
        for c in ordered:
            bx1, by1, bx2, by2 = c.crop_bbox
            area_c = max(1, (bx2 - bx1) * (by2 - by1))
            dup = False
            for k in kept:
                kx1, ky1, kx2, ky2 = k.crop_bbox
                ix1, iy1 = max(bx1, kx1), max(by1, ky1)
                ix2, iy2 = min(bx2, kx2), min(by2, ky2)
                if ix2 > ix1 and iy2 > iy1:
                    inter = (ix2 - ix1) * (iy2 - iy1)
                    union = area_c + max(1, (kx2 - kx1) * (ky2 - ky1)) - inter
                    # Only collapse if virtually identical keypoint cluster (>82% IoU AND centers very close)
                    if inter / union > 0.85:
                        # Check if actual toe/heel keypoints landed on the exact same pixel
                        c_pts = [v[:2] for kname, v in c.keypoints.items() if kname != "ankle" and v[2] > 2.5]
                        k_pts = [v[:2] for kname, v in k.keypoints.items() if kname != "ankle" and v[2] > 2.5]
                        if c_pts and k_pts:
                            dist = float(np.linalg.norm(np.mean(c_pts, axis=0) - np.mean(k_pts, axis=0)))
                            if dist < 0.12 * math.sqrt(area_c):
                                dup = True
                                break
            if not dup:
                kept.append(c)
        return kept

    def segment_verified_candidates(
        self,
        bgr: np.ndarray,
        det: ImageDetectionResult,
        verified_candidates: List[FootCandidate],
    ) -> ImageDetectionResult:
        """Run surgical SAM 2.1-Tiny segmentation on verified feet and compute exact union pixels."""
        h, w = bgr.shape[:2]
        if not verified_candidates:
            det.candidates = []
            det.union_mask = None
            det.total_foot_pixels = 0
            det.max_foot_pixels = 0
            det.area_ratio_pct = 0.0
            return det

        union_mask = np.zeros((h, w), dtype=bool)
        max_px = 0

        for cand in verified_candidates:
            cx1, cy1, cx2, cy2 = cand.crop_bbox
            cx1, cy1 = max(0, cx1), max(0, cy1)
            cx2, cy2 = min(w, cx2), min(h, cy2)
            if cx2 <= cx1 + 8 or cy2 <= cy1 + 8:
                continue
            crop = bgr[cy1:cy2, cx1:cx2]
            ch, cw = crop.shape[:2]

            if cand.keypoints:
                mask = self._segment_with_keypoints(crop, cand, cx1, cy1)
            else:
                # Macro/VLM box prompt segmentation
                pad_x, pad_y = int(cw * 0.04), int(ch * 0.04)
                box = [pad_x, pad_y, max(pad_x + 4, cw - pad_x), max(pad_y + 4, ch - pad_y)]
                res = self.sam.predict(crop, bboxes=[box], verbose=False)
                if res and res[0].masks is not None and len(res[0].masks.data) > 0:
                    m = res[0].masks.data[0].cpu().numpy() > 0.5
                    if m.shape != (ch, cw):
                        m = cv2.resize(m.astype(np.uint8), (cw, ch), interpolation=cv2.INTER_NEAREST) > 0
                    mask = m
                else:
                    mask = np.ones((ch, cw), dtype=bool)

            px_area = int(np.count_nonzero(mask))
            cand.mask_crop = mask
            cand.pixel_area = px_area
            max_px = max(max_px, px_area)

            if px_area > 0:
                ys, xs = np.where(mask)
                tx1 = cx1 + int(np.min(xs))
                ty1 = cy1 + int(np.min(ys))
                tx2 = cx1 + int(np.max(xs)) + 1
                ty2 = cy1 + int(np.max(ys)) + 1
                cand.tight_bbox = (tx1, ty1, tx2, ty2)
                union_mask[cy1:cy2, cx1:cx2] |= mask
            else:
                cand.tight_bbox = cand.crop_bbox

        total_px = int(np.count_nonzero(union_mask))
        det.candidates = verified_candidates
        det.union_mask = union_mask
        det.total_foot_pixels = total_px
        det.max_foot_pixels = max_px
        det.area_ratio_pct = round(total_px / float(w * h) * 100.0, 4)
        return det

    def _segment_with_keypoints(
        self,
        crop: np.ndarray,
        cand: FootCandidate,
        cx1: int,
        cy1: int,
    ) -> np.ndarray:
        ch, cw = crop.shape[:2]
        pos_pts: List[List[float]] = []
        valid_xy: List[np.ndarray] = []

        for name in ["big_toe", "small_toe", "heel"]:
            x, y, sc = cand.keypoints.get(name, (0.0, 0.0, 0.0))
            if sc >= 2.3:
                lx = float(np.clip(x - cx1, 1, cw - 2))
                ly = float(np.clip(y - cy1, 1, ch - 2))
                pos_pts.append([lx, ly])
                valid_xy.append(np.array([lx, ly], dtype=np.float32))

        ax, ay, asc = cand.keypoints.get("ankle", (0.0, 0.0, 0.0))
        ankle_local = None
        if asc >= 2.3:
            ankle_local = np.array([float(np.clip(ax - cx1, 1, cw - 2)), float(np.clip(ay - cy1, 1, ch - 2))], dtype=np.float32)

        if valid_xy:
            centroid = np.mean(valid_xy, axis=0)
            pos_pts.append([float(centroid[0]), float(centroid[1])])
            if ankle_local is not None:
                # Instep / arch point: 38% from ankle toward toe/heel centroid
                instep = ankle_local * 0.38 + centroid * 0.62
                pos_pts.append([float(instep[0]), float(instep[1])])
        elif ankle_local is not None:
            pos_pts.append([float(ankle_local[0]), float(ankle_local[1])])

        all_local = valid_xy + ([ankle_local] if ankle_local is not None else [])
        if len(all_local) >= 2:
            arr = np.array(all_local)
            span = float(max(np.max(arr[:, 0]) - np.min(arr[:, 0]), np.max(arr[:, 1]) - np.min(arr[:, 1]), 80.0))
        else:
            span = float(min(cw, ch) * 0.5)

        prompt_pts = list(pos_pts)
        prompt_labels = [1] * len(pos_pts)

        # Negative shin points + geometric ankle plane cut vector
        shin_unit = None
        if ankle_local is not None and cand.knee_pt is not None and cand.knee_pt[2] >= 2.3:
            knee_local = np.array([cand.knee_pt[0] - cx1, cand.knee_pt[1] - cy1], dtype=np.float32)
            vec = knee_local - ankle_local
            norm = float(np.linalg.norm(vec))
            if norm > 25.0:
                shin_unit = vec / norm
                for dist_mul in (0.30, 0.50):
                    np_pt = ankle_local + shin_unit * (span * dist_mul)
                    if 2 <= np_pt[0] < cw - 2 and 2 <= np_pt[1] < ch - 2:
                        prompt_pts.append([float(np_pt[0]), float(np_pt[1])])
                        prompt_labels.append(0)

        res = self.sam.predict(crop, points=[prompt_pts], labels=[prompt_labels], verbose=False)
        if not res or res[0].masks is None or len(res[0].masks.data) == 0:
            # Fallback to positive-only points or tight box prompt if negative points over-constrained SAM
            res = self.sam.predict(crop, points=[pos_pts], labels=[[1] * len(pos_pts)], verbose=False)
        if not res or res[0].masks is None or len(res[0].masks.data) == 0:
            pad_x, pad_y = int(cw * 0.12), int(ch * 0.12)
            box = [pad_x, pad_y, max(pad_x + 4, cw - pad_x), max(pad_y + 4, ch - pad_y)]
            res = self.sam.predict(crop, bboxes=[box], verbose=False)
        if not res or res[0].masks is None or len(res[0].masks.data) == 0:
            mask = np.zeros((ch, cw), dtype=bool)
            return mask

        mask = res[0].masks.data[0].cpu().numpy() > 0.5
        if mask.shape != (ch, cw):
            mask = cv2.resize(mask.astype(np.uint8), (cw, ch), interpolation=cv2.INTER_NEAREST) > 0

        # Geometric half-plane ankle cut so stockings/skin never bleed up the calf
        if shin_unit is not None and ankle_local is not None:
            # Ensure foot keypoints lie mostly below the cut plane
            foot_projs = [float(np.dot(pt - ankle_local, shin_unit)) for pt in valid_xy] if valid_xy else [0.0]
            max_foot_proj = max(0.0, max(foot_projs))
            cut_thresh = max(span * 0.18, max_foot_proj + span * 0.08)
            yy, xx = np.mgrid[0:ch, 0:cw]
            proj = (xx - ankle_local[0]) * shin_unit[0] + (yy - ankle_local[1]) * shin_unit[1]
            mask &= proj <= cut_thresh

        # Morphological cleanup: close small mesh gaps & keep connected components touching positive prompts
        m_u8 = mask.astype(np.uint8)
        k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
        m_u8 = cv2.morphologyEx(m_u8, cv2.MORPH_CLOSE, k_close)

        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(m_u8, connectivity=8)
        if num_labels > 2:
            keep = np.zeros((ch, cw), dtype=bool)
            matched_any = False
            for px, py in pos_pts:
                ix, iy = int(round(px)), int(round(py))
                # Check small 9px radius neighborhood around positive prompt
                y0, y1 = max(0, iy - 9), min(ch, iy + 10)
                x0, x1 = max(0, ix - 9), min(cw, ix + 10)
                sub_lbls = np.unique(labels[y0:y1, x0:x1])
                for lb in sub_lbls:
                    if lb > 0 and stats[lb, cv2.CC_STAT_AREA] >= 64:
                        keep |= labels == lb
                        matched_any = True
            if matched_any:
                mask = keep
            else:
                largest_lb = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
                mask = labels == largest_lb
        else:
            mask = m_u8 > 0

        return mask
