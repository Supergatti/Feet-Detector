"""
Feet Detector · Atelier Studio Server
Reuses the core indexing/ONNX/LAN pipeline from app.py & test-library.db (preserving 100% of existing
thumbnails, ratings, and directories) while serving the redesigned `/studio` frontend, lifting the
10-item page detection limit, adding CIE-Lab skin/gloss/aesthetic telemetry, and supporting 1-click
batch export of filtered originals.
"""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import threading
import time
import webbrowser

STUDIO_PORT = int(os.getenv("FEET_STUDIO_PORT", "5886"))
if __name__ == "__main__":
    url = f"http://127.0.0.1:{STUDIO_PORT}/"
    # Check if Studio Server is already running; if so, simply open the browser tab
    conn = HTTPConnection("127.0.0.1", STUDIO_PORT, timeout=0.35)
    try:
        conn.request("GET", "/")
        resp = conn.getresponse()
        body = resp.read(2048)
        if b"Feet Detector" in body:
            if "--quiet" not in sys.argv:
                webbrowser.open(url)
            print(f"Feet Detector Studio 已在运行: {url}", flush=True)
            raise SystemExit(0)
    except (ConnectionRefusedError, TimeoutError, PermissionError, OSError):
        pass
    finally:
        conn.close()

from flask import abort, jsonify, request, send_from_directory

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE / "local_lib"))
# Atelier's evaluation stage prefers full-precision CLIP on CUDA.  Set the
# default before any vision.Classifier is constructed; an explicit
# FEET_CLIP_BACKEND=cpu in the environment still forces the old quantized CPU
# path.  The classic 5876 server (app.py) keeps its original CPU CLIP default.
os.environ.setdefault("FEET_CLIP_BACKEND", "gpu")

import app as core  # noqa: E402
import networking  # noqa: E402

STUDIO_DIR = BASE / "studio"
STUDIO_LAN_PORT = int(os.getenv("FEET_STUDIO_LAN_PORT", str(STUDIO_PORT + 1)))

# Point Flask's default static lookup at `studio/` so the shared `/` view and the
# LAN pairing page resolve to Atelier's files, then register the `/studio/...`
# asset route explicitly (Flask registers its built-in static rule at startup,
# so changing `static_url_path` afterwards would not create a new route).
core.app.static_folder = str(STUDIO_DIR)


@core.app.get("/studio/<path:filename>")
def studio_asset(filename):
    return send_from_directory(STUDIO_DIR, filename, max_age=0)


core.app.config['STUDIO_METRICS'] = True

import studio_pipeline as pipeline  # noqa: E402

pipeline.ensure_schema()


def _load_vlm_bridge_map() -> dict[str, dict]:
    """Load deep VLM annotations from data/feet_analyzer.db if previously scanned via CLI."""
    vlm_db = BASE / "data" / "feet_analyzer.db"
    if not vlm_db.is_file():
        return {}
    out: dict[str, dict] = {}
    try:
        conn = sqlite3.connect(vlm_db, timeout=5)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT file_path, has_feet, view_angle, primary_part, visible_parts_json, "
            "wearing_state, wearing_detail, focus_status, focus_score, est_size_text, "
            "aesthetic_score, whiteness_score, rosiness_score, glossiness_score, vlm_comment "
            "FROM foot_images WHERE has_feet = 1"
        ).fetchall()
        conn.close()
        for r in rows:
            key = os.path.normcase(os.path.abspath(r["file_path"]))
            out[key] = {
                "vlm_angle": r["view_angle"],
                "vlm_part": r["primary_part"],
                "vlm_parts": json.loads(r["visible_parts_json"]) if r["visible_parts_json"] else [],
                "vlm_wear": r["wearing_state"],
                "vlm_wear_detail": r["wearing_detail"],
                "focus_status": r["focus_status"],
                "est_size": r["est_size_text"],
                "beauty": r["aesthetic_score"],
                "white": r["whiteness_score"],
                "rosy": r["rosiness_score"],
                "gloss": r["glossiness_score"],
                "comment": r["vlm_comment"],
            }
    except Exception:
        return {}
    return out


_vlm_cache: dict[str, dict] = {}
_vlm_mtime: float = 0.0


def get_vlm_bridge() -> dict[str, dict]:
    global _vlm_cache, _vlm_mtime
    vlm_db = BASE / "data" / "feet_analyzer.db"
    if vlm_db.is_file():
        mt = vlm_db.stat().st_mtime
        if mt != _vlm_mtime:
            _vlm_cache = _load_vlm_bridge_map()
            _vlm_mtime = mt
    return _vlm_cache


@core.app.get("/api/studio-list")
def studio_gallery():
    """`/api/list` plus two-stage work state, manual scores and legacy VLM data."""
    payload = core.gallery_payload(studio=True)
    items = payload['items']
    if not items:
        return core.gallery_response(payload)
    bridge = get_vlm_bridge()
    for item in items:
        evaluated_by_work = item.pop('_evaluated')
        manual_json = item.pop('_manual')
        stage = item.pop('_stage')
        item['stage'] = stage or ('evaluated' if item.get('status') != '待分析' else 'idle')

        if bridge:
            norm_p = os.path.normcase(os.path.abspath(item["path"]))
            vlm_info = bridge.get(norm_p)
            if vlm_info:
                for k, v in vlm_info.items():
                    if k in ("beauty","white","rosy","gloss") and item.get("mask_version"):
                        continue
                    if item.get(k) is None:
                        item[k] = v

        manual = None
        if manual_json:
            try:
                manual = json.loads(manual_json)
            except Exception:
                manual = None
        if manual:
            for key in pipeline.AESTHETIC_KEYS:
                if manual.get(key) is not None:
                    item[key] = manual[key]
            item["manual_scores"] = manual
        item["manual"] = bool(manual)

        stage = item["stage"]
        feet = item.get("feet") or []
        if stage == "idle":
            item["needs_detect"] = True
            item["needs_eval"] = False
            item["stage_label"] = "待检测"
        elif stage == "detected":
            item["needs_detect"] = False
            item["needs_eval"] = bool(feet)
            item["stage_label"] = "待评价" if feet else "已检测"
        else:
            item["needs_detect"] = False
            has_scores = any(item.get(k) is not None for k in pipeline.AESTHETIC_KEYS)
            item["needs_eval"] = (
                False if evaluated_by_work
                else (bool(feet) and not bool(manual) and not has_scores)
            )
            item["stage_label"] = "待评价" if item["needs_eval"] else "已评价"
    return core.gallery_response(payload)


@core.app.post("/api/studio-control")
def studio_control():
    """Two-stage jobs: fast detect (pose only) and slow evaluate (segment/classify/score)."""
    data = request.get_json(force=True) or {}
    action = data.get("action")
    if action in ("detect", "evaluate"):
        scope = data.get("scope", "page")
        if data.get("root", str(core.ROOT)) != str(core.ROOT):
            return jsonify(error="图库已切换，请刷新页面"), 409
        try:
            if scope == "page":
                started, error = pipeline.start(action, scope="page", ids=data.get("ids", []))
            elif scope == "all":
                started, error = pipeline.start(action, scope="all", force=bool(data.get("force")))
            elif scope == "one":
                started, error = pipeline.start(action, scope="one", image_id=data.get("id"))
            else:
                return jsonify(error="未知任务范围"), 400
        except ValueError as e:
            return jsonify(error=str(e)), 400
        if not started:
            return jsonify(error=error or "任务启动失败"), 409
        return jsonify(core.state)
    if action in ("pause", "resume", "stop"):
        if action == "pause":
            core.pause.set()
            core.state.update(paused=True)
        elif action == "resume":
            core.pause.clear()
            core.state.update(paused=False)
        else:
            core.stop.set()
            core.pause.clear()
            core.state.update(phase="正在停止", paused=False)
        return jsonify(core.state)
    if action == "scan":
        with core.lock:
            if data.get("root", str(core.ROOT)) != str(core.ROOT):
                return jsonify(error="图库已切换，请刷新页面"), 409
            if not core.start("scan"):
                return jsonify(error="已有任务运行中"), 409
        return jsonify(core.state)
    if action in ("page", "global", "force"):
        # Backwards compatibility for an older cached Atelier frontend.
        if data.get("root", str(core.ROOT)) != str(core.ROOT):
            return jsonify(error="图库已切换，请刷新页面"), 409
        try:
            if action == "page":
                started, error = pipeline.start("detect", scope="page", ids=data.get("ids", []))
            elif action == "global":
                started, error = pipeline.start("detect", scope="all")
            else:
                started, error = pipeline.start("detect", scope="all", force=True)
        except ValueError as e:
            return jsonify(error=str(e)), 400
        if not started:
            return jsonify(error=error or "任务启动失败"), 409
        return jsonify(core.state)
    abort(400)


@core.app.post("/api/studio-score/<int:image_id>")
def studio_score(image_id):
    """Save or clear manual aesthetic-score overrides for one evaluated image."""
    data = request.get_json(force=True) or {}
    reset = bool(data.get("reset"))
    manual = {}
    if not reset:
        for key in pipeline.AESTHETIC_KEYS:
            if key in data and data[key] is not None:
                try:
                    value = float(data[key])
                except (TypeError, ValueError):
                    return jsonify(error="分数必须是数字"), 400
                if not (0 <= value <= 10):
                    return jsonify(error="分数应在 0 到 10 之间"), 400
                manual[key] = round(value, 1)
        if not manual:
            return jsonify(error="没有可保存的分数"), 400
    with core.db() as c:
        row = c.execute(
            "SELECT id, path, token, analysis, version FROM images WHERE id=? AND active=1",
            (image_id,),
        ).fetchone()
    if not row or not Path(row["path"]).is_relative_to(core.ROOT):
        abort(404)
    work = pipeline.get_work(image_id)
    if not pipeline.has_evaluation(row, work):
        return jsonify(error="请先完成这张图的评价，再微调打分"), 409
    token_ok = bool(work and work["token"] == row["token"])
    manual_json = json.dumps(manual, ensure_ascii=False) if manual else None
    now = time.time()
    with core.db() as c:
        if token_ok:
            c.execute("UPDATE studio_work SET manual=?, updated=? WHERE image_id=?",
                      (manual_json, now, image_id))
        else:
            stage = "evaluated" if row["analysis"] and row["version"] == core.VERSION else "detected"
            c.execute(
                """INSERT INTO studio_work(image_id, token, stage, manual, updated)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(image_id) DO UPDATE SET
                     token=excluded.token, manual=excluded.manual, updated=excluded.updated""",
                (image_id, row["token"], stage, manual_json, now),
            )
    core.publish(image_id)
    return jsonify(ok=True, manual=manual or None)


@core.app.post("/api/export-copy")
def export_copy():
    """Copy currently filtered/selected images into a user-chosen destination folder (read-only on originals)."""
    if not networking.local():
        abort(403)
    data = request.get_json(force=True) or {}
    ids = data.get("ids", [])
    if not isinstance(ids, list) or not ids:
        return jsonify(error="当前没有可导出的图片"), 400
    if len(ids) > 5000:
        return jsonify(error="单次最多导出 5000 张图片"), 400

    if not core.picker.acquire(blocking=False):
        return jsonify(error="已有目录选择窗口打开"), 409
    try:
        dest_raw = core.choose_directory().strip()
        if not dest_raw:
            return jsonify(cancelled=True)
        dest_dir = Path(dest_raw).resolve()
        if dest_dir == core.ROOT.resolve():
            return jsonify(error="目标文件夹不能与当前图库根目录相同"), 400
        dest_dir.mkdir(parents=True, exist_ok=True)

        placeholders = ",".join("?" for _ in ids)
        with core.db() as c:
            rows = c.execute(
                f"SELECT id, path FROM images WHERE active=1 AND id IN ({placeholders})",
                tuple(int(x) for x in ids),
            ).fetchall()

        copied = 0
        for r in rows:
            src = Path(r["path"])
            if src.is_file() and src.resolve().is_relative_to(core.ROOT):
                target = dest_dir / src.name
                if target.exists() and target.resolve() != src.resolve():
                    stem, suf = src.stem, src.suffix
                    target = dest_dir / f"{stem}_{r['id']}{suf}"
                shutil.copy2(src, target)
                copied += 1
        return jsonify(copied=copied, destination=str(dest_dir))
    except Exception as e:
        return jsonify(error=f"导出失败 · {e}"), 500
    finally:
        core.picker.release()


def main() -> None:
    os.chdir(BASE)
    url = f"http://127.0.0.1:{STUDIO_PORT}/"

    from waitress import create_server

    server = create_server(core.app, host="127.0.0.1", port=STUDIO_PORT, threads=8)
    core.start()
    threading.Thread(
        target=networking.serve_lan,
        args=(core.app, STUDIO_LAN_PORT),
        daemon=True,
    ).start()
    # No background preload here: stage 1 (pose + SlimSAM) and stage 2 (CLIP)
    # deliberately take turns using the 4GB GPU, so each stage loads its own
    # models when its task starts and releases the previous stage's models.

    print(f"Feet Detector · Atelier Studio 已启动: {url}", flush=True)
    if "--quiet" not in sys.argv:
        webbrowser.open(url)
    server.run()


if __name__ == "__main__":
    main()
