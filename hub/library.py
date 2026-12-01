"""Kalıcı kütüphane: WAV'lar library/<kategori>/ altında, bilgileri db/library.sqlite içinde.

Dosya adı: <kategori>_<kısa-ad>_<NNNN>.wav  (NNNN kategori içinde sıra no)
Şema sürümü PRAGMA user_version ile tutulur; yeni değişiklik = MIGRATIONS'a yeni adım.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
import wave
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
from pathlib import Path

from adapters.base import GenerationResult
from hub import audio

ROOT = Path(__file__).resolve().parent.parent
LIBRARY_DIR = ROOT / "library"
DB_PATH = ROOT / "db" / "library.sqlite"
TAGS_PATH = ROOT / "rules" / "tags.json"

PLANS = ("free", "paid")
SORTABLE_COLUMNS = {"created": "s.id", "rating": "s.rating", "duration": "s.duration_s", "seq": "s.seq"}

# Her adım bir önceki sürümden bir sonrakine geçirir. Asla eski adımı değiştirme, yenisini ekle.
MIGRATIONS: list[str] = [
    # 1: ilk şema
    """
    CREATE TABLE IF NOT EXISTS sounds (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        file        TEXT NOT NULL UNIQUE,
        category    TEXT NOT NULL,
        prompt      TEXT NOT NULL,
        adapter     TEXT NOT NULL,
        model       TEXT NOT NULL,
        license     TEXT NOT NULL,
        duration_s  REAL,
        sample_rate INTEGER,
        channels    INTEGER,
        params      TEXT NOT NULL,
        rating      INTEGER,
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
    """,
    # 2: plan, tip, bpm, kısa ad, sıra no, analiz puanları
    """
    ALTER TABLE sounds ADD COLUMN plan TEXT;
    ALTER TABLE sounds ADD COLUMN tip  TEXT;
    ALTER TABLE sounds ADD COLUMN bpm  INTEGER;
    ALTER TABLE sounds ADD COLUMN name TEXT;
    ALTER TABLE sounds ADD COLUMN seq  INTEGER;
    -- v2 öncesi tüm ElevenLabs üretimleri Free planda yapıldı.
    UPDATE sounds SET plan = 'free' WHERE plan IS NULL AND adapter = 'elevenlabs_sfx';
    UPDATE sounds SET tip = CASE WHEN json_extract(params, '$.loop') THEN 'loop' ELSE 'oneshot' END;
    UPDATE sound_tags SET tag = 'loop' WHERE tag = 'loopable';
    CREATE TABLE IF NOT EXISTS sound_features (
        sound_id INTEGER NOT NULL REFERENCES sounds(id) ON DELETE CASCADE,
        feature  TEXT NOT NULL,
        value    REAL NOT NULL,
        source   TEXT NOT NULL,   -- hangi analiz aracı/sürümü
        PRIMARY KEY (sound_id, feature)
    );
    CREATE INDEX IF NOT EXISTS idx_sound_features ON sound_features(feature, value);
    """,
    # 3: sondaki sessizlik kırpılınca üreticiden gelen orijinal süre
    """
    ALTER TABLE sounds ADD COLUMN original_duration_s REAL;
    UPDATE sounds SET original_duration_s = duration_s;
    """,
    # 4: Eleven Music sözleri ve isolate_audio'nun kaynak dosyası
    """
    ALTER TABLE sounds ADD COLUMN lyrics TEXT;
    ALTER TABLE sounds ADD COLUMN source_file TEXT;
    """,
]


def _migrate(con: sqlite3.Connection) -> None:
    version = con.execute("PRAGMA user_version").fetchone()[0]
    for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
        try:
            con.executescript(f"BEGIN; {sql}; PRAGMA user_version = {i}; COMMIT;")
        except Exception:
            con.rollback()
            raise


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Bağlantı aç, şemayı güncelle, blok başarılıysa commit et, her durumda kapat."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        _migrate(con)
        with con:
            yield con
    finally:
        con.close()


# --- kurallar ---------------------------------------------------------------

def load_rules() -> dict:
    return json.loads(TAGS_PATH.read_text(encoding="utf-8"))


def slugify(text: str, max_len: int = 40) -> str:
    text = text.replace("ı", "i").replace("İ", "i")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()[:max_len].rstrip("-")


def normalize_tag(tag: str) -> str:
    return slugify(tag).replace("-", "")


def short_name(name: str) -> str:
    """Kullanıcının verdiği kısa adı dosya adına uygun hale getirir (1-3 kelime)."""
    slug = slugify(name, max_len=60)
    words = [w for w in slug.split("-") if w]
    if not words:
        raise ValueError("name boş olamaz (ör. 'tight metallic').")
    if len(words) > 3:
        raise ValueError(f"name en fazla 3 kelime olmalı, gelen: '{name}' ({len(words)} kelime).")
    return "-".join(words)


@dataclass
class TagCheck:
    category: str
    tip: str
    bpm: int | None
    tags: list[str]
    warnings: list[str] = field(default_factory=list)


def check_tags(category: str, tip: str, vibes: list[str] | None, bpm: int | None,
               bpm_any_tip: bool = False, extra_tags: list[str] | None = None) -> TagCheck:
    """bpm_any_tip: müzik/vokal için bpm oneshot'ta da kabul edilir.
    extra_tags: sözlük kontrolü olmadan eklenen tag'ler (ör. ton 'aminor', 'isolated')."""
    rules = load_rules()
    category = normalize_tag(category)
    if category not in rules["categories"]:
        raise ValueError(f"Bilinmeyen kategori '{category}'. Geçerli: {', '.join(rules['categories'])}")
    tip = normalize_tag(tip)
    if tip not in rules["tip"]:
        raise ValueError(f"tip zorunlu ve şunlardan biri olmalı: {', '.join(rules['tip'])}")
    if bpm is not None:
        if tip != "loop" and not bpm_any_tip:
            raise ValueError("bpm sadece tip='loop' iken verilebilir.")
        lo, hi = rules["bpm"]["min"], rules["bpm"]["max"]
        if not lo <= bpm <= hi:
            raise ValueError(f"bpm {lo}-{hi} arasında olmalı.")

    reserved = set(rules["tip"]) | set(rules["categories"])
    warnings: list[str] = []
    clean: set[str] = set()
    for raw in vibes or []:
        t = normalize_tag(raw)
        if not t or t in reserved or re.fullmatch(r"\d+bpm", t):
            continue  # kategori/tip/bpm ayrı alanlardan gelir
        if t not in rules["vibe"]:
            warnings.append(f"'{t}' vibe sözlüğünde yok, yine de eklendi (rules/tags.json).")
        clean.add(t)
    clean |= {normalize_tag(t) for t in extra_tags or [] if normalize_tag(t)}
    tags = sorted(clean | {category, tip} | ({f"{bpm}bpm"} if bpm else set()))
    return TagCheck(category, tip, bpm, tags, warnings)


# --- kayıt ------------------------------------------------------------------

def _wav_info(audio: bytes) -> tuple[float | None, int | None, int | None]:
    try:
        with wave.open(BytesIO(audio)) as w:
            return w.getnframes() / w.getframerate(), w.getframerate(), w.getnchannels()
    except (wave.Error, EOFError):
        return None, None, None


def _file_name(category: str, name: str, seq: int, ext: str = "wav") -> str:
    return f"{category}_{name}_{seq:04d}.{ext}"


Analyzer = Callable[[Path], tuple[dict[str, float], str]]  # -> (puanlar, kaynak adı)


@dataclass
class SavedSound:
    id: int
    path: Path
    category: str
    tags: list[str]
    duration_s: float | None
    original_duration_s: float | None = None
    features: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def save(result: GenerationResult, *, prompt: str, adapter: str, name: str, check: TagCheck,
         analyzer: Analyzer | None = None, lyrics: str | None = None,
         source_file: str | None = None) -> SavedSound:
    name = short_name(name)
    if result.plan is not None and result.plan not in PLANS:
        raise ValueError(f"Geçersiz plan '{result.plan}', olmalı: {PLANS}")
    trim = audio.trim_tail(result.audio)  # Ableton'da dosya ses bitince bitsin
    duration, sr, ch = _wav_info(trim.audio)
    folder = LIBRARY_DIR / check.category
    folder.mkdir(parents=True, exist_ok=True)

    with connect() as con:
        seq = con.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM sounds WHERE category = ?",
                          (check.category,)).fetchone()[0]
        path = folder / _file_name(check.category, name, seq, result.extension)
        if path.exists():
            raise ValueError(f"Dosya zaten var: {path}")
        cur = con.execute(
            """INSERT INTO sounds (file, category, prompt, adapter, model, license, plan, tip, bpm,
                   name, seq, duration_s, original_duration_s, sample_rate, channels, params,
                   created_at, lyrics, source_file)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (path.relative_to(LIBRARY_DIR).as_posix(), check.category, prompt, adapter,
             result.model, result.license, result.plan, check.tip, check.bpm, name, seq,
             duration, trim.original_duration_s, sr, ch,
             json.dumps(result.params, ensure_ascii=False),
             datetime.now().isoformat(timespec="seconds"), lyrics, source_file),
        )
        sound_id = cur.lastrowid
        con.executemany("INSERT INTO sound_tags (sound_id, tag) VALUES (?, ?)",
                        [(sound_id, t) for t in check.tags])
        path.write_bytes(trim.audio)  # hata olursa satırlar geri alınır

    saved = SavedSound(sound_id, path, check.category, check.tags, duration,
                       original_duration_s=trim.original_duration_s, warnings=list(check.warnings))
    if analyzer is not None:
        try:
            saved.features = analyze(sound_id, analyzer)
        except Exception as e:  # analiz başarısız olsa da ses kütüphanede kalır
            saved.warnings.append(f"Analiz yapılamadı: {e}")
    return saved


def analyze(sound_id: int, analyzer: Analyzer) -> dict[str, float]:
    """Sesi analiz eder, puanları sound_features'a yazar (varsa üzerine)."""
    with connect() as con:
        row = con.execute("SELECT file FROM sounds WHERE id = ?", (sound_id,)).fetchone()
    if row is None:
        raise ValueError(f"Ses bulunamadı: id={sound_id}")
    scores, source = analyzer(LIBRARY_DIR / row["file"])
    with connect() as con:
        # Eski analizden kalan, artık hesaplanmayan değerler (ör. decay_s) kalmasın.
        con.execute("DELETE FROM sound_features WHERE sound_id = ?", (sound_id,))
        con.executemany(
            "INSERT OR REPLACE INTO sound_features (sound_id, feature, value, source) VALUES (?,?,?,?)",
            [(sound_id, k, float(v), source) for k, v in scores.items()],
        )
    return scores


def ids_for_analysis(only_missing: bool = True) -> list[int]:
    sql = "SELECT id FROM sounds"
    if only_missing:
        sql += " WHERE id NOT IN (SELECT sound_id FROM sound_features)"
    with connect() as con:
        return [r["id"] for r in con.execute(sql + " ORDER BY id")]


def rename(sound_id: int, name: str) -> Path:
    """Sesin kısa adını değiştirir; WAV ve Ableton'ın .asd dosyasını birlikte taşır.

    Sıra no yoksa kategorideki bir sonraki numara verilir.
    """
    name = short_name(name)
    with connect() as con:
        row = con.execute("SELECT file, category, seq FROM sounds WHERE id = ?", (sound_id,)).fetchone()
        if row is None:
            raise ValueError(f"Ses bulunamadı: id={sound_id}")
        seq = row["seq"] or con.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM sounds WHERE category = ?", (row["category"],)
        ).fetchone()[0]
        old = LIBRARY_DIR / row["file"]
        new = old.with_name(_file_name(row["category"], name, seq, old.suffix.lstrip(".")))
        if new != old and new.exists():
            raise ValueError(f"Hedef dosya zaten var: {new}")
        con.execute("UPDATE sounds SET file = ?, name = ?, seq = ? WHERE id = ?",
                    (new.relative_to(LIBRARY_DIR).as_posix(), name, seq, sound_id))
        if new != old:
            old.rename(new)  # DB güncellemesi bu satır başarılı olursa commit edilir
            old_asd, new_asd = Path(f"{old}.asd"), Path(f"{new}.asd")
            if old_asd.exists():
                try:
                    old_asd.rename(new_asd)
                except OSError:
                    pass  # .asd sadece önbellek; taşınamazsa Ableton yenisini oluşturur
    return new


def rate(sound_id: int, rating: int, note: str | None = None) -> None:
    if not 1 <= rating <= 5:
        raise ValueError("rating 1 ile 5 arasında olmalı.")
    with connect() as con:
        if note is None:
            cur = con.execute("UPDATE sounds SET rating = ? WHERE id = ?", (rating, sound_id))
        else:
            cur = con.execute("UPDATE sounds SET rating = ?, notes = ? WHERE id = ?",
                              (rating, note, sound_id))
        if cur.rowcount == 0:
            raise ValueError(f"Ses bulunamadı: id={sound_id}")


# --- arama ------------------------------------------------------------------

def search(text: str | None = None, tags: list[str] | None = None, category: str | None = None,
           tip: str | None = None, min_rating: int | None = None, sort_by: str = "created",
           descending: bool = True, limit: int = 20) -> list[dict]:
    args: list = []
    direction = "DESC" if descending else "ASC"
    if sort_by in SORTABLE_COLUMNS:
        order_expr, join = SORTABLE_COLUMNS[sort_by], ""
    else:  # analiz puanına göre (ör. brightness)
        feature = normalize_tag(sort_by)
        join = "LEFT JOIN sound_features sf ON sf.sound_id = s.id AND sf.feature = ?"
        args.append(feature)
        order_expr = "sf.value"
    sql = [f"SELECT s.* FROM sounds s {join} WHERE 1=1"]
    if text:
        sql.append("AND (s.prompt LIKE ? OR s.name LIKE ? OR s.notes LIKE ? OR s.lyrics LIKE ?)")
        args += [f"%{text}%"] * 4
    if category:
        sql.append("AND s.category = ?")
        args.append(normalize_tag(category))
    if tip:
        sql.append("AND s.tip = ?")
        args.append(normalize_tag(tip))
    if min_rating is not None:
        sql.append("AND s.rating >= ?")
        args.append(min_rating)
    for tag in tags or []:
        sql.append("AND s.id IN (SELECT sound_id FROM sound_tags WHERE tag = ?)")
        args.append(normalize_tag(tag))
    sql.append(f"ORDER BY {order_expr} IS NULL, {order_expr} {direction}, s.id DESC LIMIT ?")
    args.append(max(1, min(limit, 200)))

    with connect() as con:
        rows = con.execute(" ".join(sql), args).fetchall()
        ids = [r["id"] for r in rows]
        marks = ",".join("?" * len(ids))
        tag_map: dict[int, list[str]] = {i: [] for i in ids}
        feat_map: dict[int, dict[str, float]] = {i: {} for i in ids}
        if ids:
            for t in con.execute(f"SELECT sound_id, tag FROM sound_tags WHERE sound_id IN ({marks}) "
                                 "ORDER BY tag", ids):
                tag_map[t["sound_id"]].append(t["tag"])
            for f in con.execute(f"SELECT sound_id, feature, value FROM sound_features "
                                 f"WHERE sound_id IN ({marks}) ORDER BY feature", ids):
                feat_map[f["sound_id"]][f["feature"]] = round(f["value"], 2)
    return [
        {
            "id": r["id"],
            "file": r["file"],
            "path": str(LIBRARY_DIR / r["file"]),
            "category": r["category"],
            "name": r["name"],
            "tip": r["tip"],
            "bpm": r["bpm"],
            "tags": tag_map[r["id"]],
            "rating": r["rating"],
            "notes": r["notes"],
            "features": feat_map[r["id"]],
            "prompt": r["prompt"],
            "lyrics": r["lyrics"],
            "source_file": r["source_file"],
            "model": r["model"],
            "plan": r["plan"],
            "duration_s": round(r["duration_s"], 2) if r["duration_s"] else None,
            "original_duration_s": (round(r["original_duration_s"], 2)
                                    if r["original_duration_s"] else None),
            "created_at": r["created_at"],
        }
        for r in rows
    ]
