import argparse
import csv
import json
import os
import shutil
import sys
from typing import Any, Dict, List

from feet_detector.html_album import export_html_album
from feet_detector.pipeline import OfflineFeetPipeline
from feet_detector.storage import FootDatabase
from feet_detector.vlm_analyzer import DEFAULT_VLM_MODEL


def _print_results_table(rows: List[Dict[str, Any]], show_detail: bool = True) -> None:
    if not rows:
        print("\n[查询结果] 没有找到符合筛选条件的图片。")
        return

    print(f"\n==================== 筛选结果：共匹配 {len(rows)} 张带脚图片 ====================")
    for idx, r in enumerate(rows, 1):
        vis_parts = json.loads(r["visible_parts_json"]) if r.get("visible_parts_json") else []
        vis_str = "、".join(vis_parts) if vis_parts else (r.get("primary_part") or "-")
        face_r_str = f", 脚/脸锐度比 {r['face_ratio']:.0%}" if r.get("face_ratio") is not None else ""
        print(
            f"[{idx:02d}] {r['file_name']}  ({r['img_width']}x{r['img_height']}, {r['completeness'] or '完整'}, {r['foot_count']}只脚)"
        )
        print(
            f"     ├─ 角度与部位 : 角度=【{r['view_angle']}】 | 主部位=【{r['primary_part']}】 | 可见部位=[{vis_str}]"
        )
        print(
            f"     ├─ 穿搭状态   : 【{r['wearing_state']}】 ({r['wearing_detail']})"
        )
        print(
            f"     ├─ 像素与尺码 : 脚占像素={r['total_foot_pixels']:,} px (占全图 {r['area_ratio_pct']:.2f}%, 主脚外接框 {r['bbox_width']}x{r['bbox_height']} px) | 估码: {r['est_size_text']} [{r['est_size_conf']}]"
        )
        print(
            f"     ├─ 对焦清晰度 : 【{r['focus_status']}】 清晰度分={r['focus_score']:.1f}/100 (锐度={r['foot_acutance']:.1f}, 峰值比={r['focal_ratio']:.0%}{face_r_str})"
        )
        print(
            f"     ├─ 美学与质感 : 综合好看分=★ {r['aesthetic_score']:.1f}/10 | 白皙度={r['whiteness_score']:.1f} | 红润度={r['rosiness_score']:.1f} | 光泽度={r['glossiness_score']:.1f} ({r['surface_mode']})"
        )
        if show_detail and r.get("vlm_comment"):
            print(f"     └─ 视觉简评   : {r['vlm_comment']}")


def export_csv_json(rows: List[Dict[str, Any]], csv_path: str, json_path: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    fields = [
        "file_name",
        "file_path",
        "has_feet",
        "foot_count",
        "completeness",
        "view_angle",
        "primary_part",
        "visible_parts_json",
        "wearing_state",
        "wearing_detail",
        "total_foot_pixels",
        "area_ratio_pct",
        "bbox_width",
        "bbox_height",
        "est_size_text",
        "est_size_conf",
        "focus_status",
        "focus_score",
        "focal_ratio",
        "face_ratio",
        "aesthetic_score",
        "whiteness_score",
        "rosiness_score",
        "glossiness_score",
        "vlm_comment",
    ]
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    print(f"\n[导出完成] CSV 报表: {os.path.abspath(csv_path)}")
    print(f"[导出完成] JSON 数据: {os.path.abspath(json_path)}")


def main() -> None:
    # Ensure UTF-8 console output on Windows PowerShell/CMD
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        description="Feet-Detector: 纯本地离线脚部识别、角度/部位/穿搭分析、焦内焦外诊断与多维审美筛选工具"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # 1. scan command
    p_scan = sub.add_parser("scan", help="扫描图片文件夹并建立本地脚部多维特征索引")
    p_scan.add_argument("folder", help="要扫描的图片文件夹路径，例如 E:\\Test")
    p_scan.add_argument("--db", default="data/feet_analyzer.db", help="本地 SQLite 数据库路径")
    p_scan.add_argument("--previews", default="data/previews", help="脚部抠图高亮预览图保存目录")
    p_scan.add_argument("--vlm-model", default=DEFAULT_VLM_MODEL, help="本地视觉大模型名称或本地路径")
    p_scan.add_argument("--no-recursive", action="store_true", help="不递归扫描子文件夹")
    p_scan.add_argument("--force", action="store_true", help="强制重新分析已缓存的图片")
    p_scan.add_argument("--export-csv", default="data/feet_report.csv", help="自动导出 CSV 结果路径")
    p_scan.add_argument("--export-json", default="data/feet_report.json", help="自动导出 JSON 结果路径")
    p_scan.add_argument("--export-html", default="data/feet_album.html", help="自动生成离线动态筛选相册 HTML")

    # 2. filter command
    p_flt = sub.add_parser("filter", help="按部位、角度、穿搭状态、焦内焦外、像素大小与评分多条件筛选图片")
    p_flt.add_argument("--folder", default=None, help="限定在某个源文件夹下筛选")
    p_flt.add_argument("--db", default="data/feet_analyzer.db", help="本地 SQLite 数据库路径")
    p_flt.add_argument("--all", action="store_true", help="包含未检测到脚的图片一并列出")
    p_flt.add_argument("--part", default=None, help="按部位筛选：脚趾 / 脚背 / 脚底 / 后脚跟 / 脚踝")
    p_flt.add_argument("--angle", default=None, help="按角度筛选：侧面 / 斜侧 / 俯拍 / 仰拍 / 正面 / 后视")
    p_flt.add_argument("--state", default=None, help="按状态筛选：裸足 / 丝袜 / 凉鞋 / 高跟鞋 / 短袜 / 拖鞋（也支持搜'渔网'、'黑丝'等细分词）")
    p_flt.add_argument("--focus", default=None, help="按对焦状态筛选：焦内清晰 / 焦内轻微柔焦 / 焦外虚化")
    p_flt.add_argument("--min-pixels", type=int, default=0, help="最小脚部像素面积（例如 300000）")
    p_flt.add_argument("--min-ratio", type=float, default=0.0, help="最小占全图面积百分比（例如 2.0 表示 >=2%%）")
    p_flt.add_argument("--min-score", type=float, default=0.0, help="最低综合好看评分（1~10）")
    p_flt.add_argument("--min-white", type=float, default=0.0, help="最低白皙度评分（1~10）")
    p_flt.add_argument("--min-rosy", type=float, default=0.0, help="最低红润度评分（1~10）")
    p_flt.add_argument("--min-gloss", type=float, default=0.0, help="最低光泽度评分（1~10）")
    p_flt.add_argument("--min-focus-score", type=float, default=0.0, help="最低清晰度分数（0~100）")
    p_flt.add_argument(
        "--sort-by",
        default="aesthetic_score",
        choices=[
            "aesthetic_score",
            "whiteness_score",
            "rosiness_score",
            "glossiness_score",
            "focus_score",
            "total_foot_pixels",
            "area_ratio_pct",
            "est_eu_size",
            "file_name",
        ],
        help="排序字段（默认按综合好看分 aesthetic_score 降序）",
    )
    p_flt.add_argument("--asc", action="store_true", help="升序排列（默认降序）")
    p_flt.add_argument("--limit", type=int, default=200, help="最多显示条数")
    p_flt.add_argument("--copy-to", default=None, help="可选：将筛选命中的原图一键复制到指定输出文件夹")
    p_flt.add_argument("--export-csv", default=None, help="可选：将筛选结果导出为 CSV")

    args = parser.parse_args()

    if args.cmd == "scan":
        pipe = OfflineFeetPipeline(
            db_path=args.db,
            preview_dir=args.previews,
            vlm_model=args.vlm_model,
        )
        summary = pipe.scan_folder(
            folder=args.folder,
            recursive=not args.no_recursive,
            force=args.force,
        )
        print(
            f"\n[扫描汇总] 共发现标准图片 {summary['total_discovered']} 张 | 本次处理 {summary['processed']} 张 | "
            f"检出带脚图片 {summary['feet_images_found']} 张 | 耗时 {summary['elapsed_sec']} 秒"
        )
        db = FootDatabase(args.db)
        pos_rows = db.query(folder=args.folder, only_has_feet=True, sort_by="aesthetic_score", limit=1000)
        _print_results_table(pos_rows)
        if args.export_csv and args.export_json:
            export_csv_json(pos_rows, args.export_csv, args.export_json)
        if args.export_html:
            html_p = export_html_album(pos_rows, args.export_html)
            print(f"[导出完成] 离线动态筛选相册: {html_p}")
        db.close()

    elif args.cmd == "filter":
        db = FootDatabase(args.db)
        rows = db.query(
            folder=args.folder,
            only_has_feet=not args.all,
            part=args.part,
            angle=args.angle,
            wearing_state=args.state,
            focus_status=args.focus,
            min_pixels=args.min_pixels,
            min_ratio_pct=args.min_ratio,
            min_aesthetic=args.min_score,
            min_whiteness=args.min_white,
            min_rosiness=args.min_rosy,
            min_glossiness=args.min_gloss,
            min_focus_score=args.min_focus_score,
            sort_by=args.sort_by,
            descending=not args.asc,
            limit=args.limit,
        )
        if args.all:
            print(f"\n[全部记录] 共 {len(rows)} 张图片：")
            for r in rows:
                tag = "✅有脚" if r["has_feet"] == 1 else "❌无脚"
                print(f"  {tag} | {r['file_name']} | {r.get('wearing_state') or '-'} | {r.get('primary_part') or '-'} | {r.get('vlm_comment') or ''}")
        else:
            _print_results_table(rows)

        if args.export_csv:
            json_out = os.path.splitext(args.export_csv)[0] + ".json"
            export_csv_json(rows, args.export_csv, json_out)

        if args.copy_to and rows:
            os.makedirs(args.copy_to, exist_ok=True)
            copied = 0
            for r in rows:
                src = r["file_path"]
                if os.path.isfile(src):
                    shutil.copy2(src, os.path.join(args.copy_to, r["file_name"]))
                    copied += 1
            print(f"\n[复制完成] 已将 {copied} 张符合筛选条件的原图复制到: {os.path.abspath(args.copy_to)}")
        db.close()


if __name__ == "__main__":
    main()
