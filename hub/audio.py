"""Zarf, ses sınırları ve sondaki sessizliği kırpma. Sadece numpy; analiz ve kayıt ortak kullanır."""

from __future__ import annotations

import wave
from dataclasses import dataclass
from io import BytesIO

import numpy as np

FRAME = 256          # zarf penceresi (örnek)
HOP = 64             # zarf adımı (48 kHz'de ~1.3 ms)
EPS = 1e-12
TAIL_WINDOW_S = 0.2  # gürültü tabanı için dosyanın son 200 ms'si
FLOOR_MARGIN_DB = 10  # tabanın bu kadar üstü hâlâ "ses"
END_REL_DB = -60     # ...ve tepenin en fazla bu kadar altı (çıtırtılı kuyruk gürültüsüne karşı)
SMOOTH_S = 0.05      # bitiş tespiti için zarf yumuşatma
MIN_SILENCE_GAP_DB = 45  # taban tepenin en az bu kadar altındaysa sondaki kısım sessizliktir
ONSET_DB = -50       # tepeye göre: sesin başladığı seviye
ABRUPT_END_DB = -30  # son 50 ms tepeye göre bundan yüksekse "aniden kesildi"
END_WINDOW_S = 0.05


def envelope_db(y: np.ndarray) -> np.ndarray:
    """Mono float sinyalin RMS zarfı (dBFS), HOP adımlı."""
    if y.size < FRAME:
        y = np.pad(y, (0, FRAME - y.size))
    frames = np.lib.stride_tricks.sliding_window_view(y, FRAME)[::HOP]
    return 20 * np.log10(np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1)) + EPS)


@dataclass
class Bounds:
    peak_i: int            # zarf indeksleri
    onset_i: int
    end_i: int             # sesin bittiği son zarf karesi (dahil)
    peak_db: float         # zarf tepesi (dBFS)
    floor_db: float        # son 200 ms'nin medyanı (dBFS)
    trailing_silence: bool  # dosya sonunda sessiz/taban gürültüsü bölümü var mı
    end_level_db: float    # bitişten önceki 50 ms, tepeye göre dB
    ends_abruptly: bool

    def t(self, i: int, sr: int) -> float:
        return i * HOP / sr


def bounds(y: np.ndarray, sr: int) -> Bounds:
    env = envelope_db(y)
    peak_i = int(np.argmax(env))
    peak = float(env[peak_i])
    tail = env[-max(1, int(TAIL_WINDOW_S * sr / HOP)):]
    floor = max(float(np.median(tail)), peak - 90)
    trailing = peak - floor >= MIN_SILENCE_GAP_DB
    if trailing:
        # Kuyruk gürültüsü çıtırtılı olabildiği için güç zarfını 50 ms yumuşat.
        k = max(1, int(SMOOTH_S * sr / HOP))
        smooth = 10 * np.log10(np.convolve(10 ** (env / 10), np.ones(k) / k, mode="same") + EPS)
        threshold = max(floor + FLOOR_MARGIN_DB, peak + END_REL_DB)
        loud = np.nonzero(smooth > threshold)[0]
        end_i = int(loud[-1]) if loud.size else env.size - 1
    else:
        end_i = env.size - 1
    end_i = max(end_i, peak_i)
    onset = np.nonzero(env[: peak_i + 1] >= peak + ONSET_DB)[0]
    onset_i = int(onset[0]) if onset.size else peak_i

    end_sample = min(y.size, end_i * HOP + FRAME)
    seg = y[max(0, end_sample - int(END_WINDOW_S * sr)):end_sample]
    end_level = 20 * np.log10(np.sqrt(np.mean(seg.astype(np.float64) ** 2)) + EPS) - peak
    return Bounds(peak_i, onset_i, end_i, peak, floor, trailing, float(end_level),
                  bool(end_level > ABRUPT_END_DB))


# --- WAV kırpma -------------------------------------------------------------

TRIM_MIN_S = 0.1   # bundan kısa sessizlik kırpılmaz
FADE_S = 0.03      # bitiş noktasından sonra bırakılan ve fade-out yapılan kısım


@dataclass
class TrimResult:
    audio: bytes
    original_duration_s: float
    duration_s: float
    trimmed: bool


def trim_tail(audio: bytes) -> TrimResult:
    """Sondaki sessizliği kısa bir fade ile kırpar. 16-bit PCM dışında dokunmaz."""
    with wave.open(BytesIO(audio)) as w:
        params = w.getparams()
        raw = w.readframes(params.nframes)
    sr, ch = params.framerate, params.nchannels
    original = params.nframes / sr
    if params.sampwidth != 2 or params.nframes == 0:
        return TrimResult(audio, original, original, False)

    x = np.frombuffer(raw, dtype="<i2").reshape(-1, ch)
    b = bounds(x.astype(np.float32).mean(axis=1) / 32768.0, sr)
    if not b.trailing_silence or b.ends_abruptly:
        return TrimResult(audio, original, original, False)
    fade = int(FADE_S * sr)
    cut = min(x.shape[0], b.end_i * HOP + FRAME + fade)
    if (x.shape[0] - cut) / sr < TRIM_MIN_S:
        return TrimResult(audio, original, original, False)

    out = x[:cut].astype(np.float64)
    ramp = 0.5 * (1 + np.cos(np.linspace(0, np.pi, fade)))  # 1 -> 0
    out[cut - fade:] *= ramp[:, None]
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(np.round(out).astype("<i2").tobytes())
    return TrimResult(buf.getvalue(), original, cut / sr, True)


# --- format çevirme (Music / Isolation) -------------------------------------

def _encode_wav16(x: np.ndarray, sr: int) -> bytes:
    """float (-1..1), şekil (n, kanal) -> 16-bit PCM WAV."""
    pcm = np.round(np.clip(x, -1.0, 1.0) * 32767).astype("<i2")
    buf = BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(pcm.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def decode(data: bytes) -> tuple[np.ndarray, int]:
    """Bellekteki sesi (MP3/WAV/FLAC/OGG...) float32 (n, kanal) olarak çözer."""
    import soundfile as sf
    try:
        x, sr = sf.read(BytesIO(data), dtype="float32", always_2d=True)
        return x, sr
    except Exception:
        # soundfile çözemezse geçici dosya üzerinden librosa (ör. m4a)
        import os
        import tempfile

        import librosa
        fd, tmp = tempfile.mkstemp(suffix=".bin")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            y, sr = librosa.load(tmp, sr=None, mono=False)
        finally:
            os.unlink(tmp)
        y = np.atleast_2d(y).T.astype(np.float32)
        return y, int(sr)


def to_wav16(data: bytes) -> bytes:
    """API'den gelen sesi (MP3 vb.) Ableton için 16-bit WAV'a çevirir."""
    if data[:4] == b"RIFF":
        return data
    x, sr = decode(data)
    return _encode_wav16(x, sr)


def read_range_wav16(path, start_s: float | None, end_s: float | None) -> tuple[bytes, float]:
    """Dosyanın [start, end] aralığını 16-bit WAV olarak döndürür (kaynağa dokunmaz).
    Dönen: (wav, süre_sn)."""
    from pathlib import Path

    import soundfile as sf
    path = Path(path)
    try:
        x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception:
        x, sr = decode(path.read_bytes())
    n = x.shape[0]
    a = 0 if start_s is None else int(round(start_s * sr))
    b = n if end_s is None else int(round(end_s * sr))
    a, b = max(0, a), min(n, b)
    if b - a < int(0.1 * sr):
        raise ValueError(f"Aralık çok kısa ya da dosyanın dışında (dosya {n / sr:.1f} sn).")
    return _encode_wav16(x[a:b], sr), (b - a) / sr


def duration_of(path) -> float:
    import soundfile as sf
    try:
        return float(sf.info(str(path)).duration)
    except Exception:
        x, sr = decode(open(path, "rb").read())
        return x.shape[0] / sr
