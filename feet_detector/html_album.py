import json
import os
from typing import Any, Dict, List


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Feet-Detector 本地离线脚部识别与多维筛选相册</title>
<style>
  :root {
    --bg: #0f1117; --card: #181b24; --border: #282d3d; --accent: #38bdf8;
    --emerald: #34d399; --amber: #fbbf24; --rose: #fb7185; --text: #e2e8f0; --muted: #94a3b8;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { background: var(--bg); color: var(--text); font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; padding: 20px 28px; }
  header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 18px; flex-wrap: wrap; gap: 10px; }
  h1 { font-size: 20px; font-weight: 600; color: #fff; }
  .stats { font-size: 13px; color: var(--muted); }
  .filters {
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 16px; margin-bottom: 20px; display: grid;
    grid-template-columns: repeat(auto-fill, minmax(175px, 1fr)); gap: 12px;
  }
  .f-group { display: flex; flex-direction: column; gap: 5px; }
  .f-group label { font-size: 12px; color: var(--muted); }
  select, input {
    background: #0d1017; color: var(--text); border: 1px solid var(--border);
    border-radius: 7px; padding: 7px 10px; font-size: 13px; outline: none;
  }
  select:focus, input:focus { border-color: var(--accent); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(330px, 1fr)); gap: 18px; }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    overflow: hidden; display: flex; flex-direction: column; transition: transform 0.15s, border-color 0.15s;
  }
  .card:hover { transform: translateY(-2px); border-color: #3b445e; }
  .img-wrap { position: relative; height: 240px; background: #090b10; display: flex; align-items: center; justify-content: center; overflow: hidden; cursor: pointer; }
  .img-wrap img { width: 100%; height: 100%; object-fit: contain; }
  .badge-top { position: absolute; top: 8px; left: 8px; display: flex; gap: 5px; flex-wrap: wrap; }
  .badge-score { position: absolute; top: 8px; right: 8px; background: rgba(15,17,23,0.88); border: 1px solid var(--amber); color: var(--amber); font-weight: 700; font-size: 13px; padding: 3px 8px; border-radius: 6px; }
  .tag { font-size: 11px; padding: 2px 7px; border-radius: 5px; background: rgba(15,17,23,0.85); border: 1px solid var(--border); color: var(--text); }
  .tag.state { border-color: var(--accent); color: var(--accent); }
  .tag.focus-ok { border-color: var(--emerald); color: var(--emerald); }
  .tag.focus-blur { border-color: var(--rose); color: var(--rose); }
  .body { padding: 13px 15px; display: flex; flex-direction: column; gap: 8px; font-size: 12.5px; }
  .title-row { display: flex; justify-content: space-between; align-items: center; font-weight: 600; font-size: 13.5px; color: #fff; }
  .kv { display: flex; flex-wrap: wrap; gap: 6px 12px; color: var(--muted); }
  .kv b { color: var(--text); font-weight: 500; }
  .bars { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 12px; margin-top: 2px; }
  .bar-item { display: flex; align-items: center; gap: 6px; font-size: 11.5px; }
  .bar-bg { flex: 1; height: 6px; background: #0b0d13; border-radius: 3px; overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 3px; }
  .comment { color: #cbd5e1; font-size: 12px; background: #12151e; padding: 7px 9px; border-radius: 6px; line-height: 1.45; }
  .toggle-btn { font-size: 11px; color: var(--accent); cursor: pointer; text-decoration: underline; }
</style>
</head>
<body>
<header>
  <h1>Feet-Detector 本地脚部多维识别与筛选相册</h1>
  <div class="stats" id="statsText">加载中...</div>
</header>

<div class="filters">
  <div class="f-group">
    <label>主要/可见部位</label>
    <select id="fPart">
      <option value="">全部部位</option>
      <option value="脚趾">脚趾</option>
      <option value="脚背">脚背</option>
      <option value="脚底">脚底</option>
      <option value="后脚跟">后脚跟</option>
      <option value="脚踝">脚踝</option>
    </select>
  </div>
  <div class="f-group">
    <label>拍摄角度</label>
    <select id="fAngle">
      <option value="">全部角度</option>
      <option value="侧面">侧面</option>
      <option value="斜侧">斜侧</option>
      <option value="俯拍">俯拍</option>
      <option value="仰拍">仰拍</option>
      <option value="正面">正面</option>
      <option value="后视">后视</option>
    </select>
  </div>
  <div class="f-group">
    <label>穿搭状态</label>
    <select id="fState">
      <option value="">全部状态</option>
      <option value="裸足">裸足</option>
      <option value="丝袜">丝袜 (黑丝/肉丝/网袜等)</option>
      <option value="凉鞋">凉鞋</option>
      <option value="高跟鞋">高跟鞋</option>
      <option value="短袜">短袜</option>
      <option value="拖鞋">拖鞋</option>
    </select>
  </div>
  <div class="f-group">
    <label>对焦状态 (焦内/焦外)</label>
    <select id="fFocus">
      <option value="">全部对焦状态</option>
      <option value="焦内清晰">焦内清晰</option>
      <option value="焦内轻微柔焦">焦内轻微柔焦</option>
      <option value="焦外虚化">焦外虚化</option>
      <option value="全图偏糊">全图偏糊</option>
    </select>
  </div>
  <div class="f-group">
    <label>最低综合好看分 (0~10)</label>
    <input type="number" id="fScore" min="0" max="10" step="0.5" value="0">
  </div>
  <div class="f-group">
    <label>最低像素面积 (px)</label>
    <input type="number" id="fPixels" min="0" step="50000" value="0">
  </div>
  <div class="f-group">
    <label>图片预览模式</label>
    <select id="fViewMode">
      <option value="preview">脚部抠图特写预览</option>
      <option value="full">完整原图</option>
    </select>
  </div>
  <div class="f-group">
    <label>排序方式</label>
    <select id="fSort">
      <option value="aesthetic_score">综合好看分 (高→低)</option>
      <option value="focus_score">对焦清晰度 (高→低)</option>
      <option value="total_foot_pixels">脚占像素数 (大→小)</option>
      <option value="area_ratio_pct">画面占比% (高→低)</option>
      <option value="whiteness_score">白皙度 (高→低)</option>
      <option value="rosiness_score">红润度 (高→低)</option>
      <option value="glossiness_score">光泽度 (高→低)</option>
      <option value="file_name">文件名 (A→Z)</option>
    </select>
  </div>
</div>

<div class="grid" id="grid"></div>

<script>
const DATA = __JSON_PAYLOAD__;

function fileUrl(p) {
  if (!p) return "";
  return "file:///" + p.replace(/\\\\/g, "/");
}

function render() {
  const part = document.getElementById("fPart").value;
  const angle = document.getElementById("fAngle").value;
  const state = document.getElementById("fState").value;
  const focus = document.getElementById("fFocus").value;
  const minScore = parseFloat(document.getElementById("fScore").value || "0");
  const minPx = parseInt(document.getElementById("fPixels").value || "0", 10);
  const viewMode = document.getElementById("fViewMode").value;
  const sortKey = document.getElementById("fSort").value;

  let list = DATA.filter(r => {
    if (part && !(r.primary_part === part || (r.visible_parts || []).includes(part))) return false;
    if (angle && r.view_angle !== angle) return false;
    if (state && r.wearing_state !== state && !(r.wearing_detail || "").includes(state)) return false;
    if (focus && r.focus_status !== focus) return false;
    if ((r.aesthetic_score || 0) < minScore) return false;
    if ((r.total_foot_pixels || 0) < minPx) return false;
    return true;
  });

  list.sort((a, b) => {
    if (sortKey === "file_name") return (a.file_name || "").localeCompare(b.file_name || "");
    return (b[sortKey] || 0) - (a[sortKey] || 0);
  });

  document.getElementById("statsText").textContent =
    `当前筛选匹配: ${list.length} / 共 ${DATA.length} 张带脚图片（点击任意图片可在新标签查看高清原图）`;

  const grid = document.getElementById("grid");
  grid.innerHTML = list.map(r => {
    const imgSrc = (viewMode === "preview" && r.preview_path) ? fileUrl(r.preview_path) : fileUrl(r.file_path);
    const fullSrc = fileUrl(r.file_path);
    const focusCls = (r.focus_status || "").includes("清晰") ? "focus-ok" : ((r.focus_status || "").includes("虚化") ? "focus-blur" : "");
    const vis = (r.visible_parts || []).join("·");
    return `
      <div class="card">
        <div class="img-wrap" onclick="window.open('${fullSrc}', '_blank')">
          <img src="${imgSrc}" loading="lazy" alt="${r.file_name}">
          <div class="badge-top">
            <span class="tag state">${r.wearing_state || "-"}</span>
            <span class="tag">${r.view_angle || "-"} · ${r.primary_part || "-"}</span>
            <span class="tag ${focusCls}">${r.focus_status || "-"}</span>
          </div>
          <div class="badge-score">★ ${(r.aesthetic_score || 0).toFixed(1)}</div>
        </div>
        <div class="body">
          <div class="title-row">
            <span>${r.file_name}</span>
            <span style="font-size:11.5px;color:var(--muted)">${r.completeness || "完整"} · ${r.foot_count}只脚</span>
          </div>
          <div class="kv">
            <span>可见部位: <b>${vis || r.primary_part}</b></span>
            <span>细节: <b>${r.wearing_detail || "-"}</b></span>
          </div>
          <div class="kv">
            <span>脚像素: <b>${(r.total_foot_pixels || 0).toLocaleString()} px (${(r.area_ratio_pct || 0).toFixed(2)}%)</b></span>
            <span>外接框: <b>${r.bbox_width}×${r.bbox_height}</b></span>
            <span>估码: <b>${r.est_size_text || "-"}</b></span>
          </div>
          <div class="bars">
            <div class="bar-item"><span>白皙 ${(r.whiteness_score||0).toFixed(1)}</span><div class="bar-bg"><div class="bar-fill" style="width:${(r.whiteness_score||0)*10}%;background:#f8fafc"></div></div></div>
            <div class="bar-item"><span>红润 ${(r.rosiness_score||0).toFixed(1)}</span><div class="bar-bg"><div class="bar-fill" style="width:${(r.rosiness_score||0)*10}%;background:#fb7185"></div></div></div>
            <div class="bar-item"><span>光泽 ${(r.glossiness_score||0).toFixed(1)}</span><div class="bar-bg"><div class="bar-fill" style="width:${(r.glossiness_score||0)*10}%;background:#38bdf8"></div></div></div>
            <div class="bar-item"><span>锐度 ${(r.focus_score||0).toFixed(0)}</span><div class="bar-bg"><div class="bar-fill" style="width:${r.focus_score||0}%;background:#34d399"></div></div></div>
          </div>
          <div class="comment">${r.vlm_comment || ""} <br><span style="color:var(--muted);font-size:11px">${r.focus_detail || ""}</span></div>
        </div>
      </div>
    `;
  }).join("");
}

document.querySelectorAll("select, input").forEach(el => el.addEventListener("input", render));
render();
</script>
</body>
</html>
"""


def export_html_album(rows: List[Dict[str, Any]], out_html_path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_html_path)), exist_ok=True)
    enriched = []
    for r in rows:
        item = dict(r)
        try:
            item["visible_parts"] = json.loads(r["visible_parts_json"]) if r.get("visible_parts_json") else []
        except Exception:
            item["visible_parts"] = []
        enriched.append(item)

    payload = json.dumps(enriched, ensure_ascii=False)
    html = HTML_TEMPLATE.replace("__JSON_PAYLOAD__", payload)
    with open(out_html_path, "w", encoding="utf-8") as f:
        f.write(html)
    return os.path.abspath(out_html_path)
