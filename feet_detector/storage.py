import json
import os
import sqlite3
from typing import Any, Dict, List, Optional


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS foot_images (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT UNIQUE NOT NULL,
    folder_path TEXT NOT NULL,
    file_name TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    img_width INTEGER NOT NULL,
    img_height INTEGER NOT NULL,

    has_feet INTEGER NOT NULL DEFAULT 0,
    foot_count INTEGER NOT NULL DEFAULT 0,
    completeness TEXT,
    detection_tier TEXT,
    max_kpt_score REAL DEFAULT 0.0,

    -- Pixel & Physical Size Metrics
    total_foot_pixels INTEGER DEFAULT 0,
    max_foot_pixels INTEGER DEFAULT 0,
    area_ratio_pct REAL DEFAULT 0.0,
    primary_bbox_json TEXT,
    bbox_width INTEGER DEFAULT 0,
    bbox_height INTEGER DEFAULT 0,
    est_eu_size REAL,
    est_size_text TEXT,
    est_size_conf TEXT,

    -- Semantic Recognition (Angle, Part, Wearing State)
    view_angle TEXT,
    primary_part TEXT,
    visible_parts_json TEXT,
    wearing_state TEXT,
    wearing_detail TEXT,

    -- Focus & Sharpness (In-Focus vs Out-of-Focus)
    focus_status TEXT,
    focus_score REAL DEFAULT 0.0,
    foot_acutance REAL DEFAULT 0.0,
    focal_ratio REAL DEFAULT 0.0,
    face_ratio REAL,
    focus_detail TEXT,

    -- Aesthetic & Skin/Surface Scores (1 ~ 10)
    aesthetic_score REAL DEFAULT 0.0,
    whiteness_score REAL DEFAULT 0.0,
    rosiness_score REAL DEFAULT 0.0,
    glossiness_score REAL DEFAULT 0.0,
    surface_mode TEXT,
    vlm_comment TEXT,

    -- Detailed Per-Foot JSON & Preview Crop Path
    feet_details_json TEXT,
    preview_path TEXT,
    scanned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_has_feet ON foot_images(has_feet);
CREATE INDEX IF NOT EXISTS idx_wearing_state ON foot_images(wearing_state);
CREATE INDEX IF NOT EXISTS idx_primary_part ON foot_images(primary_part);
CREATE INDEX IF NOT EXISTS idx_view_angle ON foot_images(view_angle);
CREATE INDEX IF NOT EXISTS idx_focus_status ON foot_images(focus_status);
CREATE INDEX IF NOT EXISTS idx_aesthetic_score ON foot_images(aesthetic_score);
"""


class FootDatabase:
    def __init__(self, db_path: str = "data/feet_analyzer.db"):
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def is_up_to_date(self, file_path: str, mtime: float) -> bool:
        norm_path = os.path.abspath(file_path)
        row = self.conn.execute(
            "SELECT mtime FROM foot_images WHERE file_path = ?",
            (norm_path,),
        ).fetchone()
        if row is None:
            return False
        return abs(float(row["mtime"]) - float(mtime)) < 1e-3

    def upsert_record(self, rec: Dict[str, Any]) -> None:
        cols = list(rec.keys())
        placeholders = ", ".join(["?"] * len(cols))
        updates = ", ".join([f"{c}=excluded.{c}" for c in cols if c != "file_path"])
        sql = (
            f"INSERT INTO foot_images ({', '.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(file_path) DO UPDATE SET {updates}, scanned_at=CURRENT_TIMESTAMP"
        )
        vals = [rec[c] for c in cols]
        self.conn.execute(sql, vals)
        self.conn.commit()

    def query(
        self,
        folder: Optional[str] = None,
        only_has_feet: bool = True,
        part: Optional[str] = None,
        angle: Optional[str] = None,
        wearing_state: Optional[str] = None,
        focus_status: Optional[str] = None,
        min_pixels: int = 0,
        min_ratio_pct: float = 0.0,
        min_aesthetic: float = 0.0,
        min_whiteness: float = 0.0,
        min_rosiness: float = 0.0,
        min_glossiness: float = 0.0,
        min_focus_score: float = 0.0,
        sort_by: str = "aesthetic_score",
        descending: bool = True,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []

        if folder:
            norm_folder = os.path.abspath(folder)
            clauses.append("file_path LIKE ?")
            params.append(norm_folder + "%")

        if only_has_feet:
            clauses.append("has_feet = 1")

        if part:
            clauses.append("(primary_part LIKE ? OR visible_parts_json LIKE ?)")
            params.extend([f"%{part}%", f"%{part}%"])

        if angle:
            clauses.append("view_angle LIKE ?")
            params.append(f"%{angle}%")

        if wearing_state:
            clauses.append("(wearing_state LIKE ? OR wearing_detail LIKE ?)")
            params.extend([f"%{wearing_state}%", f"%{wearing_state}%"])

        if focus_status:
            clauses.append("focus_status LIKE ?")
            params.append(f"%{focus_status}%")

        if min_pixels > 0:
            clauses.append("total_foot_pixels >= ?")
            params.append(min_pixels)

        if min_ratio_pct > 0:
            clauses.append("area_ratio_pct >= ?")
            params.append(min_ratio_pct)

        if min_aesthetic > 0:
            clauses.append("aesthetic_score >= ?")
            params.append(min_aesthetic)

        if min_whiteness > 0:
            clauses.append("whiteness_score >= ?")
            params.append(min_whiteness)

        if min_rosiness > 0:
            clauses.append("rosiness_score >= ?")
            params.append(min_rosiness)

        if min_glossiness > 0:
            clauses.append("glossiness_score >= ?")
            params.append(min_glossiness)

        if min_focus_score > 0:
            clauses.append("focus_score >= ?")
            params.append(min_focus_score)

        allowed_sorts = {
            "aesthetic_score",
            "whiteness_score",
            "rosiness_score",
            "glossiness_score",
            "focus_score",
            "total_foot_pixels",
            "area_ratio_pct",
            "est_eu_size",
            "file_name",
        }
        sort_col = sort_by if sort_by in allowed_sorts else "aesthetic_score"
        order_dir = "DESC" if descending else "ASC"

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM foot_images {where_sql} ORDER BY {sort_col} {order_dir}, file_name ASC LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
