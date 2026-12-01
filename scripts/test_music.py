"""generate_music / isolate_audio testi.

Varsayılan: kredisiz kontroller (doğrulama, telif hatası çözme, format çevirme, kaynak korunur).
--live: gerçek API ile 12 sn'lik hook üretir ve vokalini ayırır (~180 + ~200 kredi).

    uv run --no-sync python scripts/test_music.py [--live]
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters import elevenlabs_common as el  # noqa: E402
from hub import audio, library, server  # noqa: E402

ok = fail = 0


def check(cond: bool, msg: str) -> None:
    global ok, fail
    print(("OK   " if cond else "FAIL ") + msg)
    ok, fail = ok + cond, fail + (not cond)


def offline() -> None:
    # telif hatası -> öneri
    raw = json.dumps({"detail": {"status": "bad_composition_plan", "message": "copyrighted",
                                 "data": {"composition_plan_suggestion": {"chunks": []}}}}).encode()
    e = el._parse_error(400, raw)
    check(isinstance(e, el.CopyrightError) and e.suggestion == {"chunks": []},
          "bad_composition_plan -> CopyrightError + suggestion")
    raw = json.dumps({"detail": {"status": "bad_prompt", "message": "x",
                                 "data": {"prompt_suggestion": "alt prompt"}}}).encode()
    e = el._parse_error(400, raw)
    check(isinstance(e, el.CopyrightError) and e.suggestion == "alt prompt", "bad_prompt -> suggestion")

    # doğrulama: kredi harcamadan hata
    r = asyncio.run(server.generate_music(name="x", prompt="a", sections=[
        server.MusicSection(name="A")]))
    check(not r["ok"] and "ya prompt ya da sections" in r["error"].lower(), "prompt + sections birlikte hata")
    r = asyncio.run(server.generate_music(name="x", prompt="a"))
    check(not r["ok"] and "length" in r["error"], "prompt modunda length zorunlu")
    r = asyncio.run(server.generate_music(name="x", sections=[
        server.MusicSection(name="A", duration_ms=1000)]))
    check(not r["ok"] and "duration_ms" in r["error"], "duration_ms sınırı")
    r = asyncio.run(server.generate_music(name="x", sections=[server.MusicSection(name="A")],
                                          model_id="music_v1"))
    check(not r["ok"] and "v2" in r["error"], "v1 + sections hata")

    # format çevirme + aralık okuma, kaynak değişmez
    sr = 48000
    t = np.arange(sr * 2) / sr
    x = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)[:, None]
    wav = audio._encode_wav16(np.repeat(x, 2, axis=1), sr)
    tmp = library.ROOT / "analiz" / "_test_src.wav"
    tmp.parent.mkdir(exist_ok=True)
    tmp.write_bytes(wav)
    h = hashlib.sha256(tmp.read_bytes()).hexdigest()
    part, dur = audio.read_range_wav16(tmp, 0.5, 1.5)
    with wave.open(io.BytesIO(part)) as w:
        check(abs(w.getnframes() / sr - 1.0) < 1e-3 and w.getnchannels() == 2, "aralık 1.0 sn stereo")
    check(hashlib.sha256(tmp.read_bytes()).hexdigest() == h, "kaynak dosya değişmedi")
    tmp.unlink()


def live() -> None:
    hook = asyncio.run(server.generate_music(
        name="cabaret hook",
        sections=[server.MusicSection(
            name="Hook",
            lyrics="Lights go low, the night is thin\nDance with me, let the sorrow in",
            positive_styles=["1920s cabaret", "melancholic", "female vocal", "intimate",
                             "minimal accompaniment", "upright piano", "vintage"],
            negative_styles=["drums", "modern pop", "autotune"],
            duration_ms=12000)],
        bpm=125, key="A minor", tags=["cabaret", "melancholic", "vintage"]))
    print(json.dumps(hook, ensure_ascii=False, indent=1))
    if not hook["ok"]:
        check(False, "generate_music")
        return
    check(Path(hook["path"]).is_file() and "\\vocal\\" in hook["path"], "hook library/vocal'de")
    row = library.search(text="sorrow", category="vocal", limit=1)
    check(bool(row) and row[0]["id"] == hook["id"] and "sorrow" in (row[0]["lyrics"] or ""),
          "DB'de sözlerle bulunuyor")
    check(bool(hook["features"]), "analiz yapıldı")

    src = Path(hook["path"])
    h = hashlib.sha256(src.read_bytes()).hexdigest()
    iso = asyncio.run(server.isolate_audio(file=str(src), name="cabaret hook",
                                           tags=["cabaret"]))
    print(json.dumps(iso, ensure_ascii=False, indent=1))
    check(iso["ok"], "isolate_audio")
    if iso["ok"]:
        check("isolated" in iso["tags"] and Path(iso["path"]).is_file(), "isolated tag + dosya")
    check(hashlib.sha256(src.read_bytes()).hexdigest() == h, "kaynak hook değişmedi")


if __name__ == "__main__":
    offline()
    if "--live" in sys.argv:
        live()
    print(f"\n{ok} OK, {fail} FAIL")
    sys.exit(1 if fail else 0)
