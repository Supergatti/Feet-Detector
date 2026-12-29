import gc
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image


_LOCAL_VLM_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "models",
    "Qwen2.5-VL-3B-Instruct-bnb-4bit",
)
DEFAULT_VLM_MODEL = (
    _LOCAL_VLM_DIR
    if os.path.isfile(os.path.join(_LOCAL_VLM_DIR, "model.safetensors"))
    else "unsloth/Qwen2.5-VL-3B-Instruct-bnb-4bit"
)

VALID_ANGLES = ["侧面", "斜侧", "俯拍", "仰拍", "正面", "后视"]
VALID_PARTS = ["脚趾", "脚背", "脚底", "后脚跟", "脚踝"]
VALID_STATES = ["裸足", "丝袜", "短袜", "凉鞋", "高跟鞋", "拖鞋", "单鞋/靴子"]


@dataclass
class VLMFootAnalysis:
    is_real_foot: bool = False
    completeness: str = "完整"  # "完整" | "局部"
    view_angle: str = "未知"
    primary_part: str = "未知"
    visible_parts: List[str] = field(default_factory=list)
    wearing_state: str = "未知"
    wearing_detail: str = ""
    vlm_whiteness: float = 5.0
    vlm_rosiness: float = 5.0
    vlm_glossiness: float = 5.0
    aesthetic_score: float = 5.0
    vlm_eu_size: Optional[float] = None
    macro_bbox_norm: Optional[List[float]] = None
    comment: str = ""


def _resize_letterbox(bgr: np.ndarray, target_w: int, target_h: int) -> np.ndarray:
    h, w = bgr.shape[:2]
    scale = min(target_w / float(w), target_h / float(h))
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
    resized = cv2.resize(bgr, (nw, nh), interpolation=interp)
    canvas = np.full((target_h, target_w, 3), 18, dtype=np.uint8)
    y0 = (target_h - nh) // 2
    x0 = (target_w - nw) // 2
    canvas[y0 : y0 + nh, x0 : x0 + nw] = resized
    return canvas


def build_dual_panel_image(
    full_bgr: np.ndarray,
    crop_bbox: Tuple[int, int, int, int],
) -> Image.Image:
    """
    Build a 616x336 dual-panel image (exact 28x28 patch grid = 22x12 = 264 visual tokens):
    - Left (276x336): Full photo overview with thin cyan box marking candidate foot location.
    - Divider (4x336): Dark separator.
    - Right (336x336): Pure unaltered high-res zoom crop of the candidate foot.
    """
    h, w = full_bgr.shape[:2]
    x1, y1, x2, y2 = crop_bbox
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(w, x2), min(h, y2)

    overview = full_bgr.copy()
    thickness = max(3, int(round(max(h, w) / 420.0)))
    cv2.rectangle(overview, (x1, y1), (x2, y2), (255, 255, 0), thickness)

    left_panel = _resize_letterbox(overview, 276, 336)
    divider = np.full((336, 4, 3), 60, dtype=np.uint8)
    crop = full_bgr[y1:y2, x1:x2]
    if crop.size == 0:
        crop = full_bgr
    right_panel = _resize_letterbox(crop, 336, 336)

    comp_bgr = np.hstack([left_panel, divider, right_panel])
    comp_rgb = cv2.cvtColor(comp_bgr, cv2.COLOR_BGR2RGB)
    return Image.fromarray(comp_rgb)


def _extract_json_dict(text: str) -> Dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = cleaned[start : end + 1]
        candidate_fixed = re.sub(r",\s*([}\]])", r"\1", candidate)
        try:
            return json.loads(candidate_fixed)
        except json.JSONDecodeError:
            pass

    out: Dict[str, Any] = {}
    m_bool = re.search(r'"(?:ok|is_real_foot)"\s*:\s*(true|false)', cleaned, re.IGNORECASE)
    if m_bool:
        out["ok"] = m_bool.group(1).lower() == "true"
    for key in ("c", "ang", "p", "st", "dt", "cm"):
        m_str = re.search(rf'"{key}"\s*:\s*"([^"]*)"', cleaned)
        if m_str:
            out[key] = m_str.group(1)
    for key in ("w", "r", "g", "s", "eu"):
        m_num = re.search(rf'"{key}"\s*:\s*([0-9]+(?:\.[0-9]+)?)', cleaned)
        if m_num:
            out[key] = float(m_num.group(1))
    return out


class LocalFootVLM:
    """Stage 2: 100% Offline Qwen2.5-VL-3B-Instruct (4-bit NF4) Semantic & Aesthetic Foot Analyzer."""

    def __init__(self, model_id: str = DEFAULT_VLM_MODEL):
        import torch
        from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

        is_local_dir = os.path.isdir(model_id)
        self.model_id = model_id
        self.processor = AutoProcessor.from_pretrained(
            model_id,
            min_pixels=96 * 28 * 28,
            max_pixels=320 * 28 * 28,
            local_files_only=is_local_dir,
        )
        try:
            self.model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
                model_id,
                dtype="auto",
                device_map={"": 0},
                attn_implementation="sdpa",
                local_files_only=is_local_dir,
            )
        except TypeError:
            self.model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
                model_id,
                torch_dtype="auto",
                device_map={"": 0},
                attn_implementation="sdpa",
                local_files_only=is_local_dir,
            )
        except RuntimeError as e:
            if "out of memory" in str(e).lower():
                torch.cuda.empty_cache()
                self.model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
                    model_id,
                    torch_dtype="auto",
                    device_map="auto",
                    max_memory={0: "2450MiB", "cpu": "12GiB"},
                    attn_implementation="sdpa",
                    local_files_only=is_local_dir,
                )
            else:
                raise
        self.model.eval()

    def unload(self) -> None:
        import torch

        del self.model
        del self.processor
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def analyze_candidate(
        self,
        full_bgr: np.ndarray,
        crop_bbox: Tuple[int, int, int, int],
        geom_hint: str = "",
        is_macro_fullframe: bool = False,
    ) -> VLMFootAnalysis:
        import torch
        from qwen_vl_utils import process_vision_info

        if is_macro_fullframe:
            h, w = full_bgr.shape[:2]
            scale = min(1.0, 504.0 / float(max(h, w)))
            resized = cv2.resize(
                full_bgr,
                (max(28, int(w * scale)), max(28, int(h * scale))),
                interpolation=cv2.INTER_AREA,
            )
            pil_img = Image.fromarray(cv2.cvtColor(resized, cv2.COLOR_BGR2RGB))
            scene_desc = "观察整张图片，判断画面中是否能直接看到人的脚部实体。"
            macro_extra = '\n若存在人脚，"box" 填脚部归一化坐标 [x1,y1,x2,y2] (0~1000)，否则填 null。'
        else:
            pil_img = build_dual_panel_image(full_bgr, crop_bbox)
            hint_line = f"\n关键点几何测量参考：{geom_hint}。" if geom_hint else ""
            scene_desc = (
                "图片分左右两栏：左栏为全景原图（青色框标出位置），右栏为该框的高清放大图。"
                f"{hint_line}\n"
                "【核心真伪核验】：请仔细看右栏放大图！如果右栏里的主体是抱枕、靠垫、沙发垫、家具，或者只有大腿/小腿而脚被抱枕或画框完全挡住看不见脚的轮廓，ok 必须填 false！"
            )
            macro_extra = ""

        prompt = f"""{scene_desc}
请根据真实视觉内容填写真实数值（严禁照抄默认值），只输出一个 JSON 对象：
- "ok": 布尔值，右栏真实能看到脚（裸足/丝袜脚/袜子/凉鞋/鞋）为 true，被抱枕遮挡或只有腿/杂物为 false
- "c": 字符串，整只脚从脚跟到脚趾都在原图画面内填 "完整"，有一端超出原图画框或被挡一半填 "局部"（注意右栏只是放大图，请结合左栏青色框和几何参考判断整只脚在原图中是否完整！）
- "ang": 拍摄角度，从 ["侧面", "斜侧", "俯拍", "仰拍", "正面", "后视"] 选一（足弓侧影为侧面；45度既见足长又见脚趾排布为斜侧；从上往下拍为俯拍；拍脚掌底面为仰拍）
- "p": 最核心主部位，从 ["脚背", "脚底", "脚趾", "后脚跟", "脚踝"] 选一（整只脚侧面/斜侧展示足弓与脚面时主部位选 "脚背"；展示脚掌底面选 "脚底"；专门微距拍脚趾选 "脚趾"；脚趾出画只剩脚跟选 "后脚跟"）
- "vp": 数组，从 ["脚趾", "脚背", "脚底", "后脚跟", "脚踝"] 中仅勾选右栏真实能看到的部位（看不到的不要写）
- "st": 状态类别，从 ["裸足", "丝袜", "短袜", "凉鞋", "高跟鞋", "拖鞋", "单鞋/靴子"] 选一
- "dt": 具体穿搭与材质描述（如"裸足"、"肉色丝袜"、"黑色网格丝袜"、"白色凉鞋"等）
- "w": 视觉肤色白皙度评分 (1.0~10.0，根据真实亮白程度打分，有区分度)
- "r": 视觉红润气色评分 (1.0~10.0)
- "g": 表面光泽细腻质感分 (1.0~10.0)
- "s": 脚型与整体好看度综合评分 (1.0~10.0，结合足弓优美度、清晰度、构图真实打分，普通6.0，好看7.8~8.8，极惊艳9.2+)
- "eu": 估算鞋码数字（如 36.0、36.5、37.5，无法判断填 null）
- "box": null
- "cm": 20字以内精准中文点评{macro_extra}"""

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image", "image": pil_img},
                    {"type": "text", "text": prompt},
                ],
            }
        ]

        text_input = self.processor.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        image_inputs, video_inputs = process_vision_info(messages)
        inputs = self.processor(
            text=[text_input],
            images=image_inputs,
            videos=video_inputs,
            padding=True,
            return_tensors="pt",
        ).to(self.model.device)

        with torch.inference_mode():
            generated_ids = self.model.generate(
                **inputs,
                max_new_tokens=150,
                do_sample=False,
                temperature=None,
                top_p=None,
                top_k=None,
            )

        trimmed = [
            out_ids[len(in_ids) :] for in_ids, out_ids in zip(inputs.input_ids, generated_ids)
        ]
        output_text = self.processor.batch_decode(
            trimmed, skip_special_tokens=True, clean_up_tokenization_spaces=False
        )[0]

        # Immediately release per-call CUDA activation tensors to prevent 4GB WDDM memory spill
        del inputs, generated_ids, trimmed, image_inputs, video_inputs
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

        data = _extract_json_dict(output_text)
        return self._normalize_result(data)

    @staticmethod
    def _normalize_result(d: Dict[str, Any]) -> VLMFootAnalysis:
        is_real = bool(d.get("ok", d.get("is_real_foot", False)))
        comment_raw = str(d.get("cm", d.get("comment", "")))
        if not is_real:
            return VLMFootAnalysis(is_real_foot=False, comment=comment_raw or "未检测到真实可见脚部")

        comp = str(d.get("c", d.get("completeness", "完整"))).strip()
        if "局部" in comp or "部分" in comp or "半" in comp:
            comp = "局部"
        else:
            comp = "完整"

        angle = str(d.get("ang", d.get("view_angle", "斜侧"))).strip()
        if angle not in VALID_ANGLES:
            angle = next((a for a in VALID_ANGLES if a in angle), "斜侧")

        vis_raw = d.get("vp", d.get("visible_parts", []))
        if isinstance(vis_raw, str):
            vis_raw = [p.strip() for p in re.split(r"[,，、/| ]+", vis_raw) if p.strip()]
        vis_parts = [p for p in VALID_PARTS if any(p in str(x) for x in vis_raw)]

        prim = str(d.get("p", d.get("primary_part", ""))).strip()
        if prim not in VALID_PARTS:
            prim = next((p for p in VALID_PARTS if p in prim), vis_parts[0] if vis_parts else "脚背")
        if prim not in vis_parts:
            vis_parts.insert(0, prim)

        state = str(d.get("st", d.get("wearing_state", "未知"))).strip()
        detail = str(d.get("dt", d.get("wearing_detail", state))).strip()
        if state not in VALID_STATES:
            if any(k in state or k in detail for k in ("丝袜", "黑丝", "白丝", "肉丝", "渔网", "网袜", "连裤袜")):
                state = "丝袜"
            elif "裸" in state or "光脚" in state or "赤脚" in state:
                state = "裸足"
            elif "凉鞋" in state or "凉鞋" in detail:
                state = "凉鞋"
            elif "高跟" in state or "高跟" in detail:
                state = "高跟鞋"
            elif "拖鞋" in state or "拖鞋" in detail:
                state = "拖鞋"
            elif "袜" in state:
                state = "短袜"
            else:
                state = "单鞋/靴子"

        def _clamp10(val: Any, default: float = 6.0) -> float:
            try:
                f = float(val)
                return round(max(1.0, min(10.0, f)), 1)
            except (TypeError, ValueError):
                return default

        eu_val = d.get("eu", d.get("vlm_eu_size"))
        eu_float: Optional[float] = None
        if eu_val is not None:
            try:
                ef = float(eu_val)
                if 32.0 <= ef <= 47.0:
                    eu_float = round(ef * 2.0) / 2.0
            except (TypeError, ValueError):
                pass

        mb = d.get("box", d.get("macro_bbox_norm"))
        macro_box = None
        if isinstance(mb, list) and len(mb) == 4:
            try:
                macro_box = [float(x) for x in mb]
            except (TypeError, ValueError):
                macro_box = None

        return VLMFootAnalysis(
            is_real_foot=True,
            completeness=comp,
            view_angle=angle,
            primary_part=prim,
            visible_parts=vis_parts,
            wearing_state=state,
            wearing_detail=detail or state,
            vlm_whiteness=_clamp10(d.get("w", d.get("vlm_whiteness")), 6.0),
            vlm_rosiness=_clamp10(d.get("r", d.get("vlm_rosiness")), 6.0),
            vlm_glossiness=_clamp10(d.get("g", d.get("vlm_glossiness")), 6.0),
            aesthetic_score=_clamp10(d.get("s", d.get("aesthetic_score")), 6.5),
            vlm_eu_size=eu_float,
            macro_bbox_norm=macro_box,
            comment=comment_raw.strip()[:120],
        )
