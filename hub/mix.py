"""analyze_mix akışı: dosya ve referansları bul, analiz et, kompakt tablo + tam JSON.

Klasörler (repo içinde, git dışı; library/ ve snapshots/ ile aynı yerde):
  analiz/export/            Live'dan alınan mix export'ları (dosya verilmezse en yenisi)
  analiz/referans/<şarkı>/  o şarkı için seçilen referanslar
  analiz/sonuclar/          <YYYYMMDD-HHMMSS>_<dosya>.json
Hesaplama hub/mix_analysis.py'de.
"""

from __future__ import annotations

import json
import math
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np

from hub import mix_analysis as ma
from hub.library import ROOT

ANALIZ_DIR = ROOT / "analiz"
EXPORT_DIR = ANALIZ_DIR / "export"
REF_DIR = ANALIZ_DIR / "referans"
RESULT_DIR = ANALIZ_DIR / "sonuclar"
MAX_REF_COLS = 5

BAND_LABEL = {"sub": "sub 20-60", "bass": "bas 60-120", "lowmid": "lowmid 120-300",
              "mid": "mid 300-1k", "himid": "himid 1k-4k", "pres": "pres 4k-8k",
              "air": "air 8k-20k"}


def ensure_dirs() -> None:
    for d in (EXPORT_DIR, REF_DIR, RESULT_DIR):
        d.mkdir(parents=True, exist_ok=True)


def audio_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in ma.AUDIO_EXTS)


def parse_time(v: Any, name: str) -> float | None:
    """Saniye (sayı ya da "95.5") veya "dakika:saniye" ("3:12", "3:12.5")."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        t = float(v)
    else:
        s = str(v).strip()
        m = re.fullmatch(r"(\d+):(\d{1,2}(?:\.\d+)?)", s)
        try:
            t = int(m.group(1)) * 60 + float(m.group(2)) if m else float(s)
        except ValueError:
            raise ValueError(f"{name} anlaşılmadı: {v!r} (saniye ya da dakika:saniye)") from None
    if t < 0:
        raise ValueError(f"{name} negatif olamaz.")
    return t


def resolve_mix(file: str | None) -> Path:
    if file:
        p = Path(file)
        for cand in (p, EXPORT_DIR / p):
            if cand.is_file():
                return cand
        raise ValueError(f"Dosya bulunamadı: {file} (tam yol ya da analiz/export içindeki ad)")
    files = audio_files(EXPORT_DIR)
    if not files:
        raise ValueError(f"{EXPORT_DIR} boş: Live'dan mix export'unu oraya al.")
    return max(files, key=lambda f: f.stat().st_mtime)


def find_ref_folder(song: str) -> Path | None:
    """referans/<song>: tam ad, sonra büyük/küçük harf ve boşluk/tire farkı gözetmeden."""
    exact = REF_DIR / song
    if exact.is_dir():
        return exact
    norm = lambda s: re.sub(r"[\s_\-]+", "", s.lower())  # noqa: E731
    if REF_DIR.is_dir():
        for d in REF_DIR.iterdir():
            if d.is_dir() and norm(d.name) == norm(song):
                return d
    return None


def current_song(bridge_name: Callable[[], str] | None) -> tuple[str | None, str]:
    """Açık set adı (Producer Pal, sadece okuma), yoksa son snapshot'ın set adı."""
    if bridge_name is not None:
        try:
            name = bridge_name()
            if name and name != "untitled":
                return name, "açık Live set'i"
        except Exception:
            pass
    from hub import snapshot
    last = snapshot.latest_completed()
    if last is not None and last.parent.name != "untitled":
        return last.parent.name, "son snapshot"
    return None, ""


def resolve_refs(references: list[str] | None, song: str | None,
                 bridge_name: Callable[[], str] | None) -> tuple[list[Path], list[str], str | None]:
    """(dosyalar, notlar, şarkı adı)."""
    notes: list[str] = []
    if references:
        out = []
        folder = find_ref_folder(song) if song else None
        for r in references:
            p = Path(r)
            cands = [p] + ([folder / p] if folder else []) + [REF_DIR / p]
            hit = next((c for c in cands if c.is_file()), None)
            if hit is None:
                raise ValueError(f"Referans bulunamadı: {r}")
            out.append(hit)
        return out, notes, song
    src = "verilen"
    if not song:
        song, src = current_song(bridge_name)
    if not song:
        notes.append("Şarkı adı bulunamadı (set kaydedilmemiş ya da Live kapalı, snapshot yok): "
                     "referanssız analiz. song= ile verilebilir.")
        return [], notes, None
    folder = find_ref_folder(song)
    if folder is None:
        have = sorted(d.name for d in REF_DIR.iterdir() if d.is_dir()) if REF_DIR.is_dir() else []
        notes.append(f"referans/{song} klasörü yok ({src}): referanssız analiz."
                     + (f" Var olanlar: {', '.join(have)}." if have else ""))
        return [], notes, song
    files = audio_files(folder)
    if not files:
        notes.append(f"referans/{folder.name} boş: referanssız analiz.")
    return files, notes, folder.name


def _analyze_file(path: Path, start: float | None = None, end: float | None = None) -> dict:
    x, fs = ma.load_audio(path)
    full = x.shape[1] / fs
    if start is not None or end is not None:
        a = start or 0.0
        b = full if end is None else min(end, full)
        if a >= b:
            raise ValueError(f"Aralık boş: start {a:.1f} sn, end {b:.1f} sn (dosya {full:.1f} sn).")
        x = x[:, int(round(a * fs)):int(round(b * fs))]
    res = ma.analyze(x, fs)
    secs = ma.segment(res)
    return {"path": path, "res": res, "secs": secs, "full_duration": full}


# --- biçim -----------------------------------------------------------------------------------

def _mmss(t: float) -> str:
    m = int(t // 60)
    s = t - m * 60
    return f"{m}:{s:04.1f}" if abs(s - round(s)) > 0.05 else f"{m}:{int(round(s)):02d}"


def _f(x: Any, d: int = 1) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "-"
    return f"{x:.{d}f}"


def _sg(x: Any, d: int = 1) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "-"
    return f"{x:+.{d}f}"


def _mean(vals: list) -> float | None:
    v = [x for x in vals if x is not None and math.isfinite(x)]
    return sum(v) / len(v) if v else None


def _json_safe(o: Any) -> Any:
    if isinstance(o, dict):
        return {k: _json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json_safe(v) for v in o]
    if isinstance(o, Path):
        return str(o)
    if isinstance(o, np.generic):
        o = o.item()
    if isinstance(o, float):
        return round(o, 3) if math.isfinite(o) else None
    return o


def build_report(mix: dict, refs: list[dict], notes: list[str], rng_text: str,
                 json_path: Path | None, elapsed: float, song: str | None) -> str:
    A = ma.summary(mix["res"], mix["secs"])
    Bs = [ma.summary(r["res"], r["secs"]) for r in refs]
    shown = refs[:MAX_REF_COLS]
    ra = mix["res"]
    L: list[str] = [f"analyze_mix: {mix['path'].name} ({_mmss(ra['duration'])}, {ra['fs']} Hz, "
                    f"{ra['channels']}ch) | aralık: {rng_text}"]
    if refs:
        where = f" (referans/{song})" if song and all(REF_DIR in r["path"].parents for r in refs) else ""
        L.append(f"Referanslar{where}: " + " · ".join(
            f"R{i + 1}={r['path'].name}" for i, r in enumerate(refs)))
        L.append("Loudness ham. Bant/seviye farkları referanslar mix'in integrated LUFS'una "
                 "eşitlendikten sonra (" + ", ".join(
                     f"R{i + 1} {_sg(r['gain'])} dB" for i, r in enumerate(refs)) + ").")
        L.append("fark = mix - referans ortalaması; 'high' = sadece yüksek enerjili bölümler.")
    cols = ["mix"] + [f"R{i + 1}" for i in range(len(shown))] + (["fark", "f.high"] if refs else [])
    W0, W = 16, 7
    L.append("")
    L.append("metrik".ljust(W0) + "".join(c.rjust(W) for c in cols))

    def row(label: str, a: Any, bs: list, d: int = 1, diff: Any = "auto", dh: Any = None) -> None:
        cells = [_f(a, d)] + [_f(b, d) for b in bs[:MAX_REF_COLS]]
        if refs:
            if diff == "auto":
                diff = _mean([a - b for b in bs if a is not None and b is not None
                              and math.isfinite(a) and math.isfinite(b)])
            cells += [_sg(diff, d), _sg(dh, d) if dh is not None else ""]
        L.append(label.ljust(W0) + "".join(c.rjust(W) for c in cells))

    def cmp_mean(kind: str, getter: Callable[[dict], float]) -> float | None:
        return _mean([getter(r["cmp"][kind]["diff"]) for r in refs if r["cmp"].get(kind)])

    L.append("-- loudness (ham) --")
    for label, k, d in [("Integrated LUFS", "integrated_lufs", 1), ("Max short-term", "max_short_term_lufs", 1),
                        ("Max momentary", "max_momentary_lufs", 1), ("LRA LU", "lra_lu", 1),
                        ("True peak dBTP", "true_peak_dbtp", 2), ("Sample peak", "sample_peak_dbfs", 2),
                        ("PLR dB", "plr_db", 1)]:
        row(label, A[k], [b[k] for b in Bs], d)
    row("BPM", A["bpm"], [b["bpm"] for b in Bs], 1, diff=None)
    st = A["stats_all"]
    sts = [b["stats_all"] for b in Bs]
    if st:
        L.append("-- dinamik / stereo (tüm parça, 1 sn kare ortalaması) --")
        for label, k, d in [("crest dB", "crest", 1), ("low crest <120", "low_crest", 1),
                            ("L/R korelasyon", "corr", 2), ("genişlik S/M dB", "sm", 1),
                            ("S/M <120 Hz dB", "sm_low", 1)]:
            row(label, st[k], [s[k] if s else None for s in sts], d,
                diff=cmp_mean("all", lambda df, k=k: df[k]) if refs else "auto",
                dh=cmp_mean("high", lambda df, k=k: df[k]) if refs else None)
        L.append("-- bant dengesi (7 bandın toplamına göre dB, tüm parça) --")
        for b in ma.BN:
            row(BAND_LABEL[b], st["bands_n"][b], [s["bands_n"][b] if s else None for s in sts], 1,
                diff=cmp_mean("all", lambda df, b=b: df["bands"][b]) if refs else "auto",
                dh=cmp_mean("high", lambda df, b=b: df["bands"][b]) if refs else None)
        if refs:
            L.append("  (bant 'fark' = LUFS eşitlenmiş mutlak bant seviyesi farkı)")
    hs = [s for s in mix["secs"] if s["kind"] == "high"]
    L.append(f"Bölümler (mix): {len(mix['secs'])}, high {len(hs)} "
             f"({_mmss(sum(s['end'] - s['start'] for s in hs))}): "
             + ", ".join(f"{_mmss(s['start'])}-{_mmss(s['end'])}" for s in hs[:6]))
    if len(refs) > MAX_REF_COLS:
        notes.append(f"Tabloda ilk {MAX_REF_COLS} referans sütunu; fark hepsinin ortalaması.")
    L.append("")
    L.extend("Not: " + n for n in notes)
    L.append("Standart: " + " ".join(ma.STANDARD_NOTES))
    L.append(f"Süre {elapsed:.1f} sn." + (f" Tam sonuç: {json_path}" if json_path else ""))
    return "\n".join(L)


def run(file: str | None = None, references: list[str] | None = None, start: Any = None,
        end: Any = None, song: str | None = None,
        bridge_name: Callable[[], str] | None = None) -> tuple[str, Path]:
    """Analizi yapar, JSON'u kaydeder; (rapor, json yolu) döner. Hatalar ValueError."""
    t0 = time.perf_counter()
    ensure_dirs()
    a, b = parse_time(start, "start"), parse_time(end, "end")
    mix_path = resolve_mix(file)
    ref_paths, notes, song = resolve_refs(references, song, bridge_name)
    mix = _analyze_file(mix_path, a, b)
    if a is not None or b is not None:
        rng_text = f"{_mmss(a or 0)}-{_mmss(min(b, mix['full_duration']) if b is not None else mix['full_duration'])}"
        if ref_paths:
            notes.append("Aralık sadece mix'e uygulandı; referanslar tüm parça "
                         "(ayrı referans aralığı henüz yok).")
    else:
        rng_text = "tümü"
    refs = []
    for p in ref_paths:
        r = _analyze_file(p)
        il_a, il_b = mix["res"]["integrated"], r["res"]["integrated"]
        r["gain"] = il_a - il_b if math.isfinite(il_a) and math.isfinite(il_b) else 0.0
        r["cmp"] = ma.compare(mix["res"], r["res"], mix["secs"], r["secs"], r["gain"])
        refs.append(r)
    elapsed = time.perf_counter() - t0

    out = RESULT_DIR / f"{datetime.now():%Y%m%d-%H%M%S}_{mix_path.stem}.json"
    data = {
        "created": datetime.now().isoformat(timespec="seconds"),
        "file": mix_path, "range": {"start": a, "end": b, "text": rng_text}, "song": song,
        "mix": ma.summary(mix["res"], mix["secs"]),
        "references": [{"file": r["path"], "gain_db": r["gain"],
                        "summary": ma.summary(r["res"], r["secs"]), "compare": r["cmp"]}
                       for r in refs],
        "bands_hz": {n: [lo, hi] for n, lo, hi in ma.BANDS},
        "notes": notes, "standard_notes": ma.STANDARD_NOTES, "elapsed_s": elapsed,
    }
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(_json_safe(data), ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out)
    return build_report(mix, refs, notes, rng_text, out, elapsed, song), out
