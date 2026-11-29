"""analyze_mix testi: bilinen sinyallerle ölçüm doğrulaması + MCP üzerinden uçtan uca çağrı.

Çalıştır:  uv run --no-sync python scripts/test_mix.py [--keep]
  --keep: uçtan uca test dosyalarını ve sonuç JSON'larını silme

1. LUFS: 1 kHz sinüs -20 dBFS (stereo ~ -20.0, mono ~ -23.0 LUFS), pembe gürültü; pyloudnorm ile
   karşılaştırma (fark < 0.1 dB)
2. True peak: fs/4 sinüs, 45° faz (örnek tepesi true peak'ten 3.01 dB düşük)
3. Stereo: mono dosya ve L=R'de korelasyon 1, L=-R'de -1
4. MP3 decode, zaman ayrıştırma
5. Uçtan uca (MCP, hub ayrı süreç): test mix'i + analiz/referans/_test/ içinde 2 referans
   (biri mix'in -6 dB'lik kopyası: kazanç +6 dB, bant farkı ~0 çıkmalı); start/end aralığı
Uçtan uca dosyalar analiz/_test/ ve analiz/referans/_test/ altına yazılır, sonra silinir.
"""

from __future__ import annotations

import math
import shutil
import sys
import time
from pathlib import Path

import anyio
import numpy as np
import pyloudnorm
import soundfile as sf
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from hub import mix, mix_analysis as ma  # noqa: E402

TEST_DIR = mix.ANALIZ_DIR / "_test"
REF_TEST = mix.REF_DIR / "_test"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    results.append((name, ok, info))
    print(f"[{'OK' if ok else 'HATA'}] {name} {info}", file=sys.stderr)


def pink(n: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    X = np.fft.rfft(rng.standard_normal(n))
    f = np.arange(X.size)
    f[0] = 1
    y = np.fft.irfft(X / np.sqrt(f), n)
    return y / np.max(np.abs(y))


def run(x: np.ndarray, fs: int) -> dict:
    return ma.analyze(np.atleast_2d(x).astype(np.float32), fs)


def pyln(x: np.ndarray, fs: int) -> float:
    return pyloudnorm.Meter(fs).integrated_loudness(np.atleast_2d(x).T.astype(np.float64))


def unit_tests() -> None:
    fs = 48000
    t = np.arange(20 * fs) / fs
    sine = 0.1 * np.sin(2 * np.pi * 1000 * t)  # -20 dBFS tepe
    r = run(np.vstack([sine, sine]), fs)
    ref = pyln(np.vstack([sine, sine]), fs)
    check("1 kHz -20 dBFS stereo ≈ -20.0 LUFS", abs(r["integrated"] + 20.0) < 0.1
          and abs(r["integrated"] - ref) < 0.1,
          f"hub {r['integrated']:.2f}, pyloudnorm {ref:.2f}")
    r = run(sine, fs)
    ref = pyln(sine, fs)
    check("1 kHz -20 dBFS mono ≈ -23.0 LUFS (BS.1770 tek kanal)",
          abs(r["integrated"] + 23.0) < 0.1 and abs(r["integrated"] - ref) < 0.1,
          f"hub {r['integrated']:.2f}, pyloudnorm {ref:.2f}")
    check("sinüs sample peak -20 dBFS", abs(r["sample_peak"] + 20) < 0.01, f"{r['sample_peak']:.3f}")
    check("sinüs max momentary = max short-term = integrated",
          abs(r["max_momentary"] - r["integrated"]) < 0.05 and abs(r["max_short"] - r["integrated"]) < 0.05,
          f"M {r['max_momentary']:.2f} S {r['max_short']:.2f}")
    check("sinüs LRA 0", r["lra"] < 0.1, f"{r['lra']:.2f}")

    for fs_ in (44100, 48000):
        p = pink(30 * fs_, 3) * 0.5
        st = np.vstack([p, np.roll(p, 1234)])
        r = run(st, fs_)
        ref = pyln(st, fs_)
        check(f"pembe gürültü {fs_} Hz, pyloudnorm farkı < 0.1 dB", abs(r["integrated"] - ref) < 0.1,
              f"hub {r['integrated']:.2f}, pyloudnorm {ref:.2f}")

    # true peak: fs/4 sinüs, 45° faz -> örnekler ±0.3536, gerçek tepe 0.5 (-6.02 dBTP)
    n = 10 * fs
    tp_sig = 0.5 * np.sin(2 * np.pi * (fs / 4) * np.arange(n) / fs + math.pi / 4)
    fade = np.ones(n)  # tepe seviyesinde aniden başlayıp biten sinyal kenarda gerçekten taşar
    fade[:480], fade[-480:] = np.linspace(0, 1, 480), np.linspace(1, 0, 480)
    tp_sig *= fade
    r = run(np.vstack([tp_sig, tp_sig]), fs)
    check("true peak fs/4 45°: -6.02 dBTP", abs(r["true_peak"] + 6.02) < 0.1,
          f"TP {r['true_peak']:.2f}, SP {r['sample_peak']:.2f}")
    check("true peak - sample peak ≈ 3.01 dB", abs(r["true_peak"] - r["sample_peak"] - 3.01) < 0.1)
    # gerçek müzikte: pembe gürültü + clip
    p = np.clip(pink(20 * 44100, 5) * 1.6, -0.9, 0.9)
    r = run(np.vstack([p, p]), 44100)
    check("clip'li gürültüde true peak >= sample peak", r["true_peak"] >= r["sample_peak"],
          f"TP {r['true_peak']:.2f} SP {r['sample_peak']:.2f}")

    p = pink(20 * fs, 7) * 0.3
    for label, x, want in [("mono dosya", p, 1.0), ("L=R", np.vstack([p, p]), 1.0),
                           ("L=-R (ters faz)", np.vstack([p, -p]), -1.0)]:
        r = run(x, fs)
        st = ma.stats_for(r, [(0, r["duration"])])
        check(f"korelasyon {label} = {want:+.0f}", abs(st["corr"] - want) < 1e-3, f"{st['corr']:.4f}")
    r = run(np.vstack([p, pink(20 * fs, 8) * 0.3]), fs)
    st = ma.stats_for(r, [(0, r["duration"])])
    check("bağımsız L/R: korelasyon ~0, S/M ~0 dB", abs(st["corr"]) < 0.05 and abs(r["side_mid"]) < 0.3,
          f"corr {st['corr']:.3f}, S/M {r['side_mid']:.2f}")
    # 120 Hz altı mono, üstü geniş
    lo = ma.signal.sosfilt(ma.lowpass_sos(fs, 60), pink(20 * fs, 9))
    hi_l, hi_r = pink(20 * fs, 10) * 0.2, pink(20 * fs, 11) * 0.2
    hi_l = ma.signal.sosfilt(ma.signal.butter(4, 1000, "hp", fs=fs, output="sos"), hi_l)
    hi_r = ma.signal.sosfilt(ma.signal.butter(4, 1000, "hp", fs=fs, output="sos"), hi_r)
    r = run(np.vstack([lo + hi_l, lo + hi_r]), fs)
    check("bas mono, tiz geniş: S/M <120 Hz çok düşük, genel S/M 20 dB+ yüksek",
          r["side_mid_low"] < -30 and r["side_mid"] > r["side_mid_low"] + 20,
          f"S/M<120 {r['side_mid_low']:.1f}, S/M {r['side_mid']:.1f}")

    # bantlar: 2 kHz sinüs 'himid' (1k-4k) bandında (1 kHz tam sınırda, Track Tool'da 'mid'e düşer)
    s2 = 0.1 * np.sin(2 * np.pi * 2000 * t)
    r = run(np.vstack([s2, s2]), fs)
    st = ma.stats_for(r, [(0, r["duration"])])
    top = max(st["bands_n"], key=st["bands_n"].get)
    check("2 kHz sinüs himid bandında", top == "himid" and st["bands_n"]["himid"] > -0.1, top)

    # MP3 decode
    tmp = TEST_DIR / "_decode"
    tmp.mkdir(parents=True, exist_ok=True)
    p = pink(15 * 44100, 12) * 0.4
    st = np.vstack([p, np.roll(p, 50)]).T.astype(np.float32)
    sf.write(tmp / "a.wav", st, 44100)
    sf.write(tmp / "a.mp3", st, 44100, format="MP3")
    x1, _ = ma.load_audio(tmp / "a.wav")
    x2, fs2 = ma.load_audio(tmp / "a.mp3")
    l1, l2 = ma.analyze(x1, 44100)["integrated"], ma.analyze(x2, fs2)["integrated"]
    check("MP3 decode (soundfile/libsndfile)", x2.shape[0] == 2 and abs(x2.shape[1] / fs2 - 15) < 0.2
          and abs(l1 - l2) < 0.5, f"{x2.shape[1] / fs2:.2f} sn, LUFS wav {l1:.2f} mp3 {l2:.2f}")
    sf.write(tmp / "a.flac", st, 44100, format="FLAC")
    sf.write(tmp / "a.aiff", st, 44100, format="AIFF")
    ok = all(ma.load_audio(tmp / f)[0].shape[1] == st.shape[0] for f in ("a.flac", "a.aiff"))
    check("FLAC ve AIFF okunuyor", ok)
    shutil.rmtree(tmp)

    check("zaman: '1:30' = 90, '2:05.5' = 125.5, 42 = 42",
          mix.parse_time("1:30", "s") == 90 and mix.parse_time("2:05.5", "s") == 125.5
          and mix.parse_time(42, "s") == 42)


def make_e2e_files() -> tuple[Path, list[Path]]:
    """6.5 dk 'mix' WAV ve 2 MP3 referans: biri mix'in -6 dB kopyası, biri farklı tını."""
    from scipy import signal
    TEST_DIR.mkdir(parents=True, exist_ok=True)
    REF_TEST.mkdir(parents=True, exist_ok=True)
    fs = 44100

    def track(dur: float, seed: int, tilt_hz: float) -> np.ndarray:
        rng = np.random.default_rng(seed)
        n = int(dur * fs)
        w = signal.lfilter(*signal.butter(1, tilt_hz / (fs / 2)), rng.standard_normal((2, n))) * 0.3
        t = np.arange(n) / fs
        ph = t % (60 / 150)
        kick = np.sin(2 * np.pi * (50 + 200 * np.exp(-ph * 30)) * ph) * np.exp(-ph * 8)
        env = np.where((t // 30).astype(int) % 3 == 1, 0.3, 1.0)
        return np.clip((w + 0.8 * kick) * env * 0.6, -0.99, 0.99).astype(np.float32)

    m = track(390, 1, 2000)
    sf.write(TEST_DIR / "test_mix.wav", m.T, fs)
    r1 = REF_TEST / "ref_ayni_-6dB.mp3"
    r2 = REF_TEST / "ref_parlak.mp3"
    sf.write(r1, (m * 0.5).T, fs, format="MP3")
    sf.write(r2, track(360, 2, 6000).T, fs, format="MP3")
    return TEST_DIR / "test_mix.wav", [r1, r2]


async def call(session: ClientSession, tool: str, args: dict) -> tuple[str, float]:
    t = time.time()
    res = await session.call_tool(tool, args, read_timeout_seconds=600)
    return res.content[0].text, time.time() - t


async def e2e(mix_file: Path) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "hub.server"], cwd=str(ROOT))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        names = {t.name for t in (await session.list_tools()).tools}
        check("tool var: analyze_mix", "analyze_mix" in names)

        rep, dt = await call(session, "analyze_mix", {"file": str(mix_file), "song": "_test"})
        (TEST_DIR / "rapor_tum.txt").write_text(rep, encoding="utf-8")
        print("\n" + rep + "\n", file=sys.stderr)
        check("uçtan uca: rapor döndü", not rep.startswith("HATA"), f"{dt:.1f} sn, {len(rep):,} karakter")
        check("rapor <= 3000 karakter", len(rep) <= 3000, f"{len(rep)}")
        check("2 referans bulundu", "R1=" in rep and "R2=" in rep and "R3=" not in rep)
        check("-6 dB kopyası +6 dB eşitlendi", "+6.0 dB" in rep)
        jp = sorted(mix.RESULT_DIR.glob("*_test_mix.json"))[-1]
        import json
        data = json.loads(jp.read_text(encoding="utf-8"))
        ref_same = next(r for r in data["references"] if "ayni" in r["file"])
        d = ref_same["compare"]["all"]["diff"]
        check("aynı sesin kopyası: integrated ham fark ~+6 dB",
              abs(data["mix"]["integrated_lufs"] - ref_same["summary"]["integrated_lufs"] - 6.02) < 0.2)
        worst = max(abs(d["bands"][b]) for b in ma.BN if b != "air")
        check("aynı sesin kopyası: eşitlenmiş bant farkları ~0 (air hariç, MP3 kesiyor)", worst < 0.3,
              f"en büyük {worst:.2f} dB, air {d['bands']['air']:+.2f}")
        check("süre < 60 sn", dt < 60, f"{dt:.1f} sn")

        rep2, dt2 = await call(session, "analyze_mix", {"file": str(mix_file), "song": "_test",
                                                       "start": "0:30", "end": 90})
        check("aralık: 0:30-1:30 (60 sn) ve referans notu",
              "0:30-1:30" in rep2 and "1:00, " in rep2.splitlines()[0] and "referanslar tüm parça" in rep2,
              rep2.splitlines()[0])
        rep3, _ = await call(session, "analyze_mix", {"file": str(mix_file), "song": "_yok_"})
        check("referans klasörü yoksa referanssız analiz", "referanssız" in rep3 and "R1=" not in rep3)
        rep4, _ = await call(session, "analyze_mix", {"file": str(mix_file), "bogus": 1})
        check("bilinmeyen parametre hata verir", "bogus" in rep4.lower() or "extra" in rep4.lower(), rep4[:80])


def main() -> None:
    keep = "--keep" in sys.argv
    unit_tests()
    mix_file, _ = make_e2e_files()
    try:
        anyio.run(e2e, mix_file)
    finally:
        if not keep:
            shutil.rmtree(TEST_DIR, ignore_errors=True)
            shutil.rmtree(REF_TEST, ignore_errors=True)
            for f in mix.RESULT_DIR.glob("*_test_mix.json"):
                f.unlink()
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} OK", file=sys.stderr)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
