import gc
import hashlib
import json
import math
import multiprocessing as mp
import os
import pickle
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from tqdm import tqdm

from dataclasses import asdict
from .detector import FootCandidate, FootDetectorSegmenter, ImageDetectionResult, load_image_bgr
from .metrics import compute_focus_metrics, compute_surface_metrics
from .storage import FootDatabase
from .vlm_analyzer import DEFAULT_VLM_MODEL, LocalFootVLM, VLMFootAnalysis


SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def discover_images(folder: str, recursive: bool = True) -> List[str]:
    """Scan folder for standard image files (automatically skips .MOV/.NEF RAW sidecars)."""
    folder_abs = os.path.abspath(folder)
    found: List[str] = []
    if os.path.isfile(folder_abs):
        ext = os.path.splitext(folder_abs)[1].lower()
        if ext in SUPPORTED_IMAGE_EXTS:
            return [folder_abs]
        return []

    if recursive:
        for root, _, files in os.walk(folder_abs):
            for fn in files:
                if os.path.splitext(fn)[1].lower() in SUPPORTED_IMAGE_EXTS:
                    found.append(os.path.join(root, fn))
    else:
        for fn in os.listdir(folder_abs):
            full = os.path.join(folder_abs, fn)
            if os.path.isfile(full) and os.path.splitext(fn)[1].lower() in SUPPORTED_IMAGE_EXTS:
                found.append(full)

    found.sort()
    return found


def _save_preview_overlay(
    bgr: np.ndarray,
    det: ImageDetectionResult,
    preview_dir: str,
    file_path: str,
) -> Optional[str]:
    if det.union_mask is None or not det.candidates:
        return None
    os.makedirs(preview_dir, exist_ok=True)
    h, w = bgr.shape[:2]

    # Crop around union of all verified feet with context margin for crisp preview card
    ys, xs = np.where(det.union_mask)
    if xs.size == 0:
        return None
    x1, y1 = int(np.min(xs)), int(np.min(ys))
    x2, y2 = int(np.max(xs)), int(np.max(ys))
    span = max(x2 - x1, y2 - y1, 240)
    pad = int(span * 0.55)
    cx1, cy1 = max(0, x1 - pad), max(0, y1 - pad)
    cx2, cy2 = min(w, x2 + pad), min(h, y2 + pad)

    crop = bgr[cy1:cy2, cx1:cx2].copy()
    sub_mask = det.union_mask[cy1:cy2, cx1:cx2]

    # Draw subtle translucent emerald contour + mask highlight
    contours, _ = cv2.findContours(sub_mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    overlay = crop.copy()
    overlay[sub_mask] = (overlay[sub_mask] * 0.72 + np.array([80, 240, 120], dtype=np.uint8) * 0.28).astype(np.uint8)
    thickness = max(2, crop.shape[0] // 180)
    cv2.drawContours(overlay, contours, -1, (0, 255, 140), thickness)

    # Resize preview to max 640px long edge
    ch, cw = overlay.shape[:2]
    scale = min(1.0, 640.0 / float(max(ch, cw)))
    if scale < 1.0:
        overlay = cv2.resize(overlay, (max(1, int(cw * scale)), max(1, int(ch * scale))), interpolation=cv2.INTER_AREA)

    key = hashlib.md5(os.path.abspath(file_path).encode("utf-8")).hexdigest()[:12]
    base = os.path.splitext(os.path.basename(file_path))[0]
    out_path = os.path.join(preview_dir, f"{base}_{key}.jpg")
    ok, buf = cv2.imencode(".jpg", overlay, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    if ok:
        buf.tofile(out_path)
        return out_path
    return None


def _pass1_pose_worker(todo_files: List[str], device: str, out_pkl_path: str) -> None:
    """Run ONNXRuntime RTMW pose in an isolated child process so 100% of its CUDA arena is freed on exit."""
    det_engine = FootDetectorSegmenter(device=device, enable_pose=True, enable_sam=False)
    results: Dict[str, Any] = {}
    for f in tqdm(todo_files, desc="阶段1 关键点初筛"):
        try:
            st = os.stat(f)
            bgr, w, h = load_image_bgr(f)
            det = det_engine.detect_candidates(bgr)
            results[f] = ("ok", (st.st_size, st.st_mtime), det)
        except Exception as exc:
            results[f] = ("err", str(exc), None)
    with open(out_pkl_path, "wb") as fp:
        pickle.dump(results, fp)


class OfflineFeetPipeline:
    """
    3-Pass VRAM-Safe Offline Pipeline tailored for 4GB GPUs (e.g. RTX 3050 Ti):
      Pass 1: RTMW-X-L 133-kpt fast candidate scan across all target images (~0.2s/img).
      Pass 2: Local 4-bit Qwen2.5-VL-3B verification + angle/part/wearing/aesthetic scoring on candidate images.
      Pass 3: SAM 2.1-Tiny surgical ankle-cut pixel segmentation + optical focus (in/out-of-focus) + CIE-Lab skin metrics.
    """

    def __init__(
        self,
        db_path: str = "data/feet_analyzer.db",
        preview_dir: str = "data/previews",
        vlm_model: str = DEFAULT_VLM_MODEL,
        device: str = "cuda",
    ):
        self.db_path = db_path
        self.preview_dir = preview_dir
        self.vlm_model = vlm_model
        self.device = device

    def scan_folder(
        self,
        folder: str,
        recursive: bool = True,
        force: bool = False,
        save_previews: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.time()
        all_files = discover_images(folder, recursive=recursive)
        db = FootDatabase(self.db_path)

        todo_files: List[str] = []
        skipped = 0
        for f in all_files:
            try:
                st = os.stat(f)
            except OSError:
                continue
            if not force and db.is_up_to_date(f, st.st_mtime):
                skipped += 1
            else:
                todo_files.append(f)

        if not todo_files:
            print(f"[Feet-Detector] 共发现 {len(all_files)} 张图片，全部已是最新缓存（跳过 {skipped} 张）。如需重跑请加 --force。")
            rows = db.query(folder=folder, only_has_feet=True, limit=10000)
            db.close()
            return {
                "total_discovered": len(all_files),
                "processed": 0,
                "skipped": skipped,
                "feet_images_found": len(rows),
                "elapsed_sec": round(time.time() - t0, 1),
            }

        print(f"[Feet-Detector] 待处理图片: {len(todo_files)} 张 (跳过已缓存: {skipped} 张)")

        # =========================================================================
        # PASS 1: Fast RTMW-X-L 133-Keypoint Candidate Extraction (Isolated Process)
        # =========================================================================
        print("\n[阶段 1/3] 正在运行 RTMW 133点全身+足部6关键点极速初筛（独立显存进程）...")
        tmp_fd, tmp_pkl = tempfile.mkstemp(suffix="_pass1.pkl")
        os.close(tmp_fd)
        try:
            ctx = mp.get_context("spawn")
            proc = ctx.Process(target=_pass1_pose_worker, args=(todo_files, self.device, tmp_pkl))
            proc.start()
            proc.join()
            if proc.exitcode != 0:
                raise RuntimeError(f"阶段1关键点初筛子进程异常退出 (code={proc.exitcode})")
            with open(tmp_pkl, "rb") as fp:
                raw_pass1 = pickle.load(fp)
        finally:
            if os.path.exists(tmp_pkl):
                os.remove(tmp_pkl)

        pass1_cache: Dict[str, Tuple[Tuple[int, float], ImageDetectionResult]] = {}
        images_with_candidates: List[str] = []
        for f, (status, meta, det) in raw_pass1.items():
            if status != "ok":
                print(f"  [警告] 读取/初筛失败 {f}: {meta}")
                continue
            (fsize, fmtime) = meta
            pass1_cache[f] = ((fsize, fmtime), det)
            if det.candidates:
                images_with_candidates.append(f)
            else:
                self._store_negative(db, f, fsize, fmtime, det.width, det.height, "RTMW初筛无脚部")

        print(f"[阶段 1/3] 初筛完成：{len(todo_files) - len(images_with_candidates)} 张确认无脚已直接排除，{len(images_with_candidates)} 张进入本地视觉大模型精筛与识别。")

        # =========================================================================
        # PASS 2: 100% Local Offline Qwen2.5-VL-3B Verification & Semantic Scoring
        # =========================================================================
        vlm_cache_path = os.path.join(os.path.dirname(os.path.abspath(self.db_path)), "vlm_step_cache.json")
        vlm_step_cache: Dict[str, Any] = {}
        if os.path.isfile(vlm_cache_path):
            try:
                with open(vlm_cache_path, "r", encoding="utf-8") as cf:
                    vlm_step_cache = json.load(cf)
            except Exception:
                vlm_step_cache = {}

        verified_map: Dict[str, List[Tuple[FootCandidate, VLMFootAnalysis]]] = {}
        if images_with_candidates:
            need_vlm_load = any(
                f"{os.path.abspath(f)}:{pass1_cache[f][0][1]:.3f}:{cand.crop_bbox}" not in vlm_step_cache
                for f in images_with_candidates
                for cand in pass1_cache[f][1].candidates
            )
            vlm: Optional[LocalFootVLM] = None
            if need_vlm_load:
                print(f"\n[阶段 2/3] 正在加载本地离线视觉模型 ({self.vlm_model}) 识别角度/部位/状态/审美评分...")
                vlm = LocalFootVLM(model_id=self.vlm_model)
            else:
                print("\n[阶段 2/3] 命中本地视觉模型增量缓存，直接复用识别结果...")

            for f in tqdm(images_with_candidates, desc="阶段2 视觉模型精筛"):
                (fsize, fmtime), det = pass1_cache[f]
                bgr = None
                w, h = det.width, det.height
                kept_pairs: List[Tuple[FootCandidate, VLMFootAnalysis]] = []

                ordered_cands = sorted(det.candidates, key=lambda c: c.max_score, reverse=True)

                for cand in ordered_cands:
                    is_macro = cand.tier == "macro"
                    ckey = f"{os.path.abspath(f)}:{fmtime:.3f}:{cand.crop_bbox}"
                    if ckey in vlm_step_cache:
                        analysis = VLMFootAnalysis(**vlm_step_cache[ckey])
                    else:
                        if bgr is None:
                            bgr, w, h = load_image_bgr(f)
                        assert vlm is not None
                        analysis = vlm.analyze_candidate(
                            full_bgr=bgr,
                            crop_bbox=cand.crop_bbox,
                            geom_hint=cand.geom_part_hint,
                            is_macro_fullframe=is_macro,
                        )
                        vlm_step_cache[ckey] = asdict(analysis)
                        try:
                            with open(vlm_cache_path, "w", encoding="utf-8") as cf:
                                json.dump(vlm_step_cache, cf, ensure_ascii=False)
                        except Exception:
                            pass
                    if analysis.is_real_foot:
                        if is_macro and analysis.macro_bbox_norm:
                            nx1, ny1, nx2, ny2 = analysis.macro_bbox_norm
                            cand.crop_bbox = (
                                int(max(0, min(w - 1, nx1 / 1000.0 * w))),
                                int(max(0, min(h - 1, ny1 / 1000.0 * h))),
                                int(max(1, min(w, nx2 / 1000.0 * w))),
                                int(max(1, min(h, ny2 / 1000.0 * h))),
                            )
                        # Cross-check completeness with geometric border clipping
                        if "超出画面" in cand.geom_part_hint:
                            analysis.completeness = "局部"
                            if "后脚跟" in cand.geom_part_hint and "脚趾" in analysis.visible_parts:
                                btoe_sc = cand.keypoints.get("big_toe", (0, 0, 0))[2]
                                stoe_sc = cand.keypoints.get("small_toe", (0, 0, 0))[2]
                                if max(btoe_sc, stoe_sc) < 1.5 and "后脚跟" in analysis.visible_parts:
                                    analysis.visible_parts = [p for p in analysis.visible_parts if p != "脚趾"] or ["后脚跟"]
                                    if analysis.primary_part == "脚趾":
                                        analysis.primary_part = analysis.visible_parts[0]

                        kept_pairs.append((cand, analysis))

                if kept_pairs:
                    verified_map[f] = kept_pairs
                else:
                    self._store_negative(db, f, fsize, fmtime, w, h, "VLM复核排除(非脚部或被完全遮挡)")

            if vlm is not None:
                vlm.unload()
                del vlm

        print(f"[阶段 2/3] 视觉精筛完成：共确认 {len(verified_map)} 张图片包含真实可见脚部！")

        # =========================================================================
        # PASS 3: Surgical SAM 2.1-Tiny Pixel Mask + Optical Focus + CIE-Lab Metrics
        # =========================================================================
        if verified_map:
            print("\n[阶段 3/3] 正在运行 SAM2.1 像素级抠图、焦内/焦外锐度诊断与 CIE-Lab 白皙/红润/光泽量化...")
            seg_engine = FootDetectorSegmenter(device=self.device, enable_pose=False, enable_sam=True)
            for f in tqdm(list(verified_map.keys()), desc="阶段3 像素分割与量化"):
                (fsize, fmtime), det = pass1_cache[f]
                pairs = verified_map[f]
                bgr, w, h = load_image_bgr(f)

                ver_cands = [p[0] for p in pairs]
                det = seg_engine.segment_verified_candidates(bgr, det, ver_cands)

                if det.union_mask is None or det.total_foot_pixels < 64:
                    self._store_negative(db, f, fsize, fmtime, w, h, "分割有效像素过小")
                    continue

                # Primary foot = largest pixel area (or highest keypoint score)
                best_idx = int(np.argmax([c.pixel_area for c in det.candidates]))
                prim_cand = det.candidates[best_idx]
                prim_vlm = pairs[best_idx][1]

                # Aggregate visible parts across all visible feet in the image
                all_vis_parts: List[str] = []
                for _, va in pairs:
                    for pt in va.visible_parts:
                        if pt not in all_vis_parts:
                            all_vis_parts.append(pt)

                # Optical Focus & In-focus vs Out-of-focus Metrics
                focus_m = compute_focus_metrics(bgr, det.union_mask, det.face_bbox)

                # Objective CIE-Lab Whiteness, Rosiness, Glossiness
                surf_m = compute_surface_metrics(
                    bgr=bgr,
                    foot_union_mask=det.union_mask,
                    wearing_state=prim_vlm.wearing_state,
                    wearing_detail=prim_vlm.wearing_detail,
                    face_bbox=det.face_bbox,
                )

                # Fuse Objective Lab Metrics + VLM Visual Perception into calibrated 1~10 scores
                if prim_vlm.wearing_state == "裸足":
                    whiteness = round(0.55 * surf_m.obj_whiteness + 0.45 * prim_vlm.vlm_whiteness, 1)
                    rosiness = round(0.55 * surf_m.obj_rosiness + 0.45 * prim_vlm.vlm_rosiness, 1)
                    glossiness = round(0.50 * surf_m.obj_glossiness + 0.50 * prim_vlm.vlm_glossiness, 1)
                elif prim_vlm.wearing_state in ("丝袜", "凉鞋", "拖鞋"):
                    whiteness = round(0.40 * surf_m.obj_whiteness + 0.60 * prim_vlm.vlm_whiteness, 1)
                    rosiness = round(0.35 * surf_m.obj_rosiness + 0.65 * prim_vlm.vlm_rosiness, 1)
                    glossiness = round(0.55 * surf_m.obj_glossiness + 0.45 * prim_vlm.vlm_glossiness, 1)
                else:
                    whiteness = round(prim_vlm.vlm_whiteness, 1)
                    rosiness = round(prim_vlm.vlm_rosiness, 1)
                    glossiness = round(0.55 * surf_m.obj_glossiness + 0.45 * prim_vlm.vlm_glossiness, 1)

                # Slightly reward sharp in-focus detail and penalize heavy blur in final aesthetic score
                focus_adj = 0.3 if focus_m.focus_status == "焦内清晰" else (-0.5 if focus_m.focus_status in ("焦外虚化", "全图偏糊") else 0.0)
                completeness_adj = -0.3 if prim_vlm.completeness == "局部" else 0.0
                final_aesthetic = round(float(np.clip(prim_vlm.aesthetic_score + focus_adj + completeness_adj, 1.0, 10.0)), 1)

                # Fuse Anthropometric + VLM Shoe Size Estimate
                est_eu, est_text, est_conf = self._fuse_shoe_size(prim_cand, prim_vlm)

                tx1, ty1, tx2, ty2 = prim_cand.tight_bbox
                bw, bh = max(0, tx2 - tx1), max(0, ty2 - ty1)

                preview_path = None
                if save_previews:
                    preview_path = _save_preview_overlay(bgr, det, self.preview_dir, f)

                per_foot_details = []
                for c, va in pairs:
                    fx1, fy1, fx2, fy2 = c.tight_bbox
                    per_foot_details.append({
                        "side": "左脚" if c.side == "L" else ("右脚" if c.side == "R" else "特写"),
                        "pixel_area": c.pixel_area,
                        "area_pct": round(c.pixel_area / float(w * h) * 100.0, 3),
                        "bbox": [fx1, fy1, fx2, fy2],
                        "bbox_size": f"{fx2 - fx1}x{fy2 - fy1}",
                        "kpt_max_score": round(c.max_score, 2),
                        "completeness": va.completeness,
                        "view_angle": va.view_angle,
                        "primary_part": va.primary_part,
                        "visible_parts": va.visible_parts,
                        "wearing_state": va.wearing_state,
                        "wearing_detail": va.wearing_detail,
                    })

                rec = {
                    "file_path": os.path.abspath(f),
                    "folder_path": os.path.dirname(os.path.abspath(f)),
                    "file_name": os.path.basename(f),
                    "file_size": fsize,
                    "mtime": fmtime,
                    "img_width": w,
                    "img_height": h,
                    "has_feet": 1,
                    "foot_count": len(det.candidates),
                    "completeness": "完整" if any(va.completeness == "完整" for _, va in pairs) else "局部",
                    "detection_tier": prim_cand.tier,
                    "max_kpt_score": round(max(c.max_score for c in det.candidates), 2),
                    "total_foot_pixels": det.total_foot_pixels,
                    "max_foot_pixels": det.max_foot_pixels,
                    "area_ratio_pct": det.area_ratio_pct,
                    "primary_bbox_json": json.dumps([tx1, ty1, tx2, ty2]),
                    "bbox_width": bw,
                    "bbox_height": bh,
                    "est_eu_size": est_eu,
                    "est_size_text": est_text,
                    "est_size_conf": est_conf,
                    "view_angle": prim_vlm.view_angle,
                    "primary_part": prim_vlm.primary_part,
                    "visible_parts_json": json.dumps(all_vis_parts, ensure_ascii=False),
                    "wearing_state": prim_vlm.wearing_state,
                    "wearing_detail": prim_vlm.wearing_detail,
                    "focus_status": focus_m.focus_status,
                    "focus_score": focus_m.focus_score,
                    "foot_acutance": focus_m.foot_acutance,
                    "focal_ratio": focus_m.focal_ratio,
                    "face_ratio": focus_m.face_ratio,
                    "focus_detail": focus_m.focus_detail,
                    "aesthetic_score": final_aesthetic,
                    "whiteness_score": whiteness,
                    "rosiness_score": rosiness,
                    "glossiness_score": glossiness,
                    "surface_mode": surf_m.measurement_mode,
                    "vlm_comment": prim_vlm.comment,
                    "feet_details_json": json.dumps(per_foot_details, ensure_ascii=False),
                    "preview_path": preview_path,
                }
                db.upsert_record(rec)

            seg_engine.unload_gpu()
            del seg_engine

        elapsed = round(time.time() - t0, 1)
        all_positive = db.query(folder=folder, only_has_feet=True, limit=10000)
        db.close()
        return {
            "total_discovered": len(all_files),
            "processed": len(todo_files),
            "skipped": skipped,
            "feet_images_found": len(all_positive),
            "elapsed_sec": elapsed,
        }

    @staticmethod
    def _fuse_shoe_size(
        cand: FootCandidate,
        vlm_res: VLMFootAnalysis,
    ) -> Tuple[Optional[float], str, str]:
        g_eu = cand.geom_eu_size
        v_eu = vlm_res.vlm_eu_size

        if g_eu is not None and v_eu is not None:
            fused = round((0.60 * g_eu + 0.40 * v_eu) * 2.0) / 2.0
            lo = int(math.floor(fused - 0.5))
            hi = lo + 1
            return fused, f"约{lo}~{hi}码 ({fused:.1f}码)", "中(小腿比例+视觉联合推算)"
        elif g_eu is not None:
            lo = int(g_eu - 0.5)
            return g_eu, f"约{lo}~{lo + 1}码 ({g_eu:.1f}码)", cand.geom_size_conf
        elif v_eu is not None:
            lo = int(v_eu - 0.5)
            return v_eu, f"约{lo}~{lo + 1}码 (仅视觉参考)", "低(无小腿参照/视觉估测)"
        else:
            return None, "无法可靠估码(局部或透视遮挡)", cand.geom_size_conf

    @staticmethod
    def _store_negative(
        db: FootDatabase,
        file_path: str,
        file_size: int,
        mtime: float,
        w: int,
        h: int,
        note: str,
    ) -> None:
        rec = {
            "file_path": os.path.abspath(file_path),
            "folder_path": os.path.dirname(os.path.abspath(file_path)),
            "file_name": os.path.basename(file_path),
            "file_size": file_size,
            "mtime": mtime,
            "img_width": w,
            "img_height": h,
            "has_feet": 0,
            "foot_count": 0,
            "vlm_comment": note,
        }
        db.upsert_record(rec)
