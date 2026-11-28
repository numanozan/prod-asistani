"""Kalıcı kütüphane: WAV dosyaları library/<kategori>/ altında, bilgileri db/library.sqlite içinde."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path

from adapters.base import GenerationResult

ROOT = Path(__file__).resolve().parent.parent
LIBRARY_DIR = ROOT / "library"
DB_PATH = ROOT / "db" / "library.sqlite"
TAGS_PATH = ROOT / "rules" / "tags.json"

SCHEMA = """
CREATE TABLE IF NOT EXISTS sounds (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    file        TEXT NOT NULL UNIQUE,      -- library/ köküne göre yol
    category    TEXT NOT NULL,
    prompt      TEXT NOT NULL,
    adapter     TEXT NOT NULL,
    model       TEXT NOT NULL,
    license     TEXT NOT NULL,
    duration_s  REAL,
    sample_rate INTEGER,
    channels    INTEGER,
    params      TEXT NOT NULL,             -- JSON: üreticiye giden parametreler
    rating      INTEGER,                   -- ileride: 1-5
    notes       TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sound_tags (
    sound_id INTEGER NOT NULL REFERENCES sounds(id) ON DELETE CASCADE,
    tag      TEXT NOT NULL,
    PRIMARY KEY (sound_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_sound_tags_tag ON sound_tags(tag);
CREATE INDEX IF NOT EXISTS idx_sounds_category ON sounds(category);
"""


def load_rules() -> dict:
    return json.loads(TAGS_PATH.read_text(encoding="utf-8"))


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Bağlantı aç, blok başarılıysa commit et, her durumda kapat."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.executescript(SCHEMA)
        with con:
            yield con
    finally:
        con.close()


def normalize_tag(tag: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", slugify(tag))


def slugify(text: str, max_len: int = 40) -> str:
    text = text.replace("ı", "i").replace("İ", "i")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:max_len].rstrip("-") or "ses"


def _wav_info(audio: bytes) -> tuple[float | None, int | None, int | None]:
    try:
        with wave.open(BytesIO(audio)) as w:
            return w.getnframes() / w.getframerate(), w.getframerate(), w.getnchannels()
    except (wave.Error, EOFError):
        return None, None, None


@dataclass
class SavedSound:
    id: int
    path: Path
    category: str
    tags: list[str]
    duration_s: float | None


def save(result: GenerationResult, *, prompt: str, adapter: str, category: str,
         tags: list[str]) -> SavedSound:
    rules = load_rules()
    category = normalize_tag(category)
    if category not in rules["categories"]:
        raise ValueError(f"Bilinmeyen kategori '{category}'. Geçerli: {', '.join(rules['categories'])}")
    clean_tags = sorted({t for t in (normalize_tag(x) for x in tags) if t} | {category})

    now = datetime.now()
    folder = LIBRARY_DIR / category
    folder.mkdir(parents=True, exist_ok=True)
    base = f"{category}_{slugify(prompt)}_{now:%Y%m%d-%H%M%S}"
    path = folder / f"{base}.{result.extension}"
    n = 2
    while path.exists():
        path = folder / f"{base}-{n}.{result.extension}"
        n += 1

    duration, sr, ch = _wav_info(result.audio)
    path.write_bytes(result.audio)
    try:
        with connect() as con:
            cur = con.execute(
                """INSERT INTO sounds (file, category, prompt, adapter, model, license,
                       duration_s, sample_rate, channels, params, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (path.relative_to(LIBRARY_DIR).as_posix(), category, prompt, adapter,
                 result.model, result.license, duration, sr, ch,
                 json.dumps(result.params, ensure_ascii=False), now.isoformat(timespec="seconds")),
            )
            sound_id = cur.lastrowid
            con.executemany("INSERT INTO sound_tags (sound_id, tag) VALUES (?, ?)",
                            [(sound_id, t) for t in clean_tags])
    except Exception:
        path.unlink(missing_ok=True)  # veritabanına yazılamayan dosya kütüphanede kalmasın
        raise
    return SavedSound(sound_id, path, category, clean_tags, duration)


def search(text: str | None = None, tags: list[str] | None = None,
           category: str | None = None, limit: int = 20) -> list[dict]:
    sql = ["SELECT s.*, GROUP_CONCAT(t.tag, ',') AS tags FROM sounds s",
           "LEFT JOIN sound_tags t ON t.sound_id = s.id WHERE 1=1"]
    args: list = []
    if text:
        sql.append("AND s.prompt LIKE ?")
        args.append(f"%{text}%")
    if category:
        sql.append("AND s.category = ?")
        args.append(normalize_tag(category))
    for tag in tags or []:
        sql.append("AND s.id IN (SELECT sound_id FROM sound_tags WHERE tag = ?)")
        args.append(normalize_tag(tag))
    sql.append("GROUP BY s.id ORDER BY s.id DESC LIMIT ?")
    args.append(max(1, min(limit, 200)))
    with connect() as con:
        rows = con.execute(" ".join(sql), args).fetchall()
    return [
        {
            "id": r["id"],
            "path": str(LIBRARY_DIR / r["file"]),
            "category": r["category"],
            "tags": sorted((r["tags"] or "").split(",")) if r["tags"] else [],
            "prompt": r["prompt"],
            "model": r["model"],
            "duration_s": round(r["duration_s"], 2) if r["duration_s"] else None,
            "created_at": r["created_at"],
        }
        for r in rows
    ]
