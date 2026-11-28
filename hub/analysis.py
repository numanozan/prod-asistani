"""librosa tabanlı ses analizi. Puanlar kategori içinde sıralama içindir, algısal model değildir.

0-100 puanlar:
  brightness  spektral ağırlık merkezi, log ölçek (20 Hz=0, 20 kHz=100)
  hardness    atak sertliği: tepenin %10'undan %50'sine süre (1 ms=100, 200 ms=0)
  boominess   150 Hz altındaki enerji yüzdesi
  sharpness   5 kHz üstündeki enerji yüzdesi
  noisiness   spektral düzlük dB (-60 dB saf ton=0, 0 dB beyaz gürültü=100)
Ham ölçüler:
  centroid_hz, attack_ms, decay_s (tepeden -40 dB'e; tepe sondaysa 0),
  loudness_db (aktif bölüm RMS, dBFS), peak_db
  tempo       sadece 4 sn ve üstü seslerde (loop'lar için) tahmini BPM
"""

from __future__ import annotations

from pathlib import Path

SOURCE_VERSION = "prod-asistani-analysis-1"


def _score(x: float) -> float:
    return float(min(100.0, max(0.0, x)))


def analyze_file(path: Path) -> tuple[dict[str, float], str]:
    import librosa  # ağır import, sadece analizde
    import numpy as np

    y, sr = librosa.load(str(path), sr=None, mono=True)
    if y.size == 0 or not np.any(y):
        raise ValueError("Ses boş ya da tamamen sessiz.")
    eps = 1e-12
    peak = float(np.max(np.abs(y)))

    # Zarf: ~1.3 ms çözünürlük (48 kHz'de hop 64)
    hop = 64
    env = librosa.feature.rms(y=y, frame_length=256, hop_length=hop, center=True)[0]
    i_peak = int(np.argmax(env))
    env_peak = float(env[i_peak]) + eps
    above10 = np.nonzero(env[: i_peak + 1] >= 0.1 * env_peak)[0]
    i10 = int(above10[0]) if above10.size else i_peak
    # %10 -> %50: distorted/sustain seslerde tepe gövdenin ortasında olabildiği için %90 değil
    i50 = int(np.nonzero(env[: i_peak + 1] >= 0.5 * env_peak)[0][0])
    attack_ms = max((i50 - i10) * hop / sr * 1000, 1000 * hop / sr)
    below = np.nonzero(env[i_peak:] < env_peak * 10 ** (-40 / 20))[0]
    decay_s = (below[0] if below.size else env.size - i_peak) * hop / sr

    # Spektrum: enerjiye göre ağırlıklı ortalama
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=512)) ** 2
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    frame_energy = S.sum(axis=0) + eps
    weights = frame_energy / frame_energy.sum()
    spectrum = S @ weights
    total = spectrum.sum() + eps
    centroid = float((freqs * spectrum).sum() / total)
    flatness = librosa.feature.spectral_flatness(S=S, power=2.0)[0]

    active = env >= env_peak * 10 ** (-40 / 20)
    rms_active = float(np.sqrt(np.mean(env[active] ** 2))) if active.any() else env_peak

    scores = {
        "brightness": _score(100 * np.log10(max(centroid, 20) / 20) / 3),
        "hardness": _score(100 * (1 - np.log10(attack_ms) / np.log10(200))),
        "boominess": _score(100 * spectrum[freqs < 150].sum() / total),
        "sharpness": _score(100 * spectrum[freqs > 5000].sum() / total),
        # düzlük dB: -60 dB (saf ton) = 0, 0 dB (beyaz gürültü) = 100
        "noisiness": _score(100 + 100 / 60 * 10 * np.log10(float((flatness * weights).sum()) + eps)),
        "centroid_hz": centroid,
        "attack_ms": float(attack_ms),
        "decay_s": float(decay_s),
        "loudness_db": 20 * np.log10(rms_active + eps),
        "peak_db": 20 * np.log10(peak + eps),
    }
    if y.size / sr >= 4:
        tempo, _ = librosa.beat.beat_track(y=y, sr=sr)
        scores["tempo"] = float(np.atleast_1d(tempo)[0])
    return {k: float(v) for k, v in scores.items()}, f"librosa {librosa.__version__} / {SOURCE_VERSION}"
