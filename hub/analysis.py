"""librosa tabanlı ses analizi. Puanlar kategori içinde sıralama içindir, algısal model değildir.

0-100 puanlar:
  brightness    spektral ağırlık merkezi, log ölçek (20 Hz=0, 20 kHz=100)
  hardness      atak sertliği: tepenin %10'undan %50'sine süre (1 ms=100, 200 ms=0)
  boominess     150 Hz altındaki enerji yüzdesi
  sharpness     5 kHz üstündeki enerji yüzdesi
  noisiness     spektral düzlük dB (-60 dB saf ton=0, 0 dB beyaz gürültü=100)
  tonality      atak sonrası, 200 Hz üstü enerjinin belirgin dar tepelerdeki yüzdesi
  inharmonicity tonal tepelerin harmonik seriye (tam sayı oranlarına) uymayan enerji yüzdesi
                (tonality >= 5 iken)
  metallic      tonality x inharmonicity x çınlama süresi (0.5 sn ve üstü tam puan).
                Referans: oransız zil ~98, harmonik synth stab ~8, gürültü hat 0.
Ham ölçüler:
  centroid_hz, attack_ms, peak_db (örnek tepesi, dBFS)
  active_duration_s   sesin başlangıcı (tepe -50 dB) ile bitişi (taban gürültüsünün 6 dB üstü) arası
  loudness_db         aktif bölümde tepenin 20 dB yakınındaki karelerin ortalaması (dBFS);
                      sessizlik ve sönen kuyruk hariç
  loudness_max_db     en yüksek 100 ms pencerenin RMS'i (dBFS); perkusif seslerde algıya daha yakın
  end_level_db        bitişten önceki 50 ms, tepeye göre dB
  ends_abruptly       1 = zirveye yakın seviyede kesiliyor (end_level_db > -30), 0 = söner
  decay_s             tepeden -40 dB'e (ya da bitişe) süre; sadece ends_abruptly=0 iken
  ring_s              tonal tepelerin tepeden 30 dB düşene kadar süresi (tonality >= 5 iken)
  tempo               sadece 4 sn ve üstü seslerde tahmini BPM
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from hub import audio

SOURCE_VERSION = "prod-asistani-analysis-2"

TONAL_PROMINENCE_DB = 12   # tepe, frekansta yerel medyanın bu kadar üstünde olmalı
TONAL_MIN_HZ = 200
HARMONIC_TOLERANCE = 0.015  # |f / f0 - en yakın tam sayı| bundan küçükse harmonik
RING_FULL_S = 0.5
LOUDNESS_GATE_DB = -20     # loudness_db sadece tepenin bu kadar yakınındaki kareler


def _score(x: float) -> float:
    return float(min(100.0, max(0.0, x)))


def _tonal(y: np.ndarray, sr: int, start_s: float, end_s: float) -> dict[str, float]:
    """Atak sonrası ortalama spektrumda dar tepeleri bulur; tonality, inharmonicity, ring."""
    import librosa
    import scipy.ndimage as ndi

    n_fft, hop = 4096, 512
    S = np.abs(librosa.stft(y, n_fft=n_fft, hop_length=hop)) ** 2
    freqs = librosa.fft_frequencies(sr=sr, n_fft=n_fft)
    a = min(S.shape[1] - 1, int(start_s * sr / hop))
    b = max(a + 1, min(S.shape[1], int(np.ceil(end_s * sr / hop)) + 1))
    spec = S[:, a:b].mean(axis=1) + 1e-20
    sdb = 10 * np.log10(spec)
    prominence = sdb - ndi.median_filter(sdb, size=31, mode="nearest")
    band = freqs >= TONAL_MIN_HZ
    local_max = sdb == ndi.maximum_filter(sdb, size=5, mode="nearest")
    peaks = np.nonzero(band & local_max & (prominence > TONAL_PROMINENCE_DB))[0]
    peaks = peaks[np.argsort(-spec[peaks])][:12]

    total = spec[band].sum()
    energy = np.array([spec[max(0, i - 1):i + 2].sum() for i in peaks])
    tonality = 100 * energy.sum() / total if peaks.size else 0.0
    out = {"tonality": _score(tonality), "metallic": 0.0}
    if out["tonality"] < 5:  # tonal kısım yok denecek kadar az: harmoniklik/çınlama anlamsız
        return out
    out["inharmonicity"] = 0.0

    # Harmonik mi? En güçlü tepelerden birini f0 adayı al, en iyi uyan adayı seç.
    f = freqs[peaks]
    if peaks.size >= 2:
        best = 0.0
        for f0 in sorted(f)[:4]:
            ratio = f / f0
            fits = np.abs(ratio - np.round(ratio)) <= HARMONIC_TOLERANCE * np.maximum(1, np.round(ratio))
            if fits.sum() >= 2:  # f0 tek başına "harmonik seri" sayılmaz
                best = max(best, energy[fits].sum() / energy.sum())
        out["inharmonicity"] = _score(100 * (1 - best))

    # Çınlama: tepe bölgelerinin enerjisi zamanla ne kadar sürüyor.
    rows = np.unique(np.clip(np.concatenate([peaks - 1, peaks, peaks + 1]), 0, S.shape[0] - 1))
    track = 10 * np.log10(S[rows, :].sum(axis=0) + 1e-20)
    t_peak = int(np.argmax(track[: b]))
    below = np.nonzero(track[t_peak:b] < track[t_peak] - 30)[0]
    ring_s = (below[0] if below.size else b - t_peak) * hop / sr
    out["ring_s"] = float(ring_s)
    out["metallic"] = _score(out["tonality"] * out["inharmonicity"] / 100
                             * min(1.0, ring_s / RING_FULL_S))
    return out


def analyze_file(path: Path) -> tuple[dict[str, float], str]:
    import librosa  # ağır import, sadece analizde

    y, sr = librosa.load(str(path), sr=None, mono=True)
    if y.size == 0 or not np.any(y):
        raise ValueError("Ses boş ya da tamamen sessiz.")
    eps = audio.EPS
    bnd = audio.bounds(y, sr)
    env_db = audio.envelope_db(y)
    env = 10 ** (env_db / 20)
    env_peak = 10 ** (bnd.peak_db / 20)
    hop = audio.HOP

    # Atak: tepenin %10'undan %50'sine
    i10 = int(np.nonzero(env[: bnd.peak_i + 1] >= 0.1 * env_peak)[0][0])
    i50 = int(np.nonzero(env[: bnd.peak_i + 1] >= 0.5 * env_peak)[0][0])
    attack_ms = max((i50 - i10) * hop / sr * 1000, 1000 * hop / sr)

    # Aktif bölüm: başlangıçtan bitişe
    s0 = bnd.onset_i * hop
    s1 = min(y.size, bnd.end_i * hop + audio.FRAME)
    active = y[s0:s1].astype(np.float64)
    # Kapılı ortalama: aktif bölümde tepenin LOUDNESS_GATE_DB yakınındaki kareler.
    seg = env_db[bnd.onset_i:bnd.end_i + 1]
    gated = seg[seg >= bnd.peak_db + LOUDNESS_GATE_DB]
    loudness = 10 * np.log10(np.mean(10 ** (gated / 10)) + eps)
    win = max(1, int(0.1 * sr))
    if active.size > win:
        csum = np.concatenate([[0.0], np.cumsum(active ** 2)])
        loud_max = 20 * np.log10(np.sqrt(((csum[win:] - csum[:-win]) / win).max()) + eps)
    else:
        loud_max = loudness

    # Spektrum (aktif bölüm, enerjiye göre ağırlıklı)
    S = np.abs(librosa.stft(y[s0:s1], n_fft=2048, hop_length=512)) ** 2
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    frame_energy = S.sum(axis=0) + eps
    weights = frame_energy / frame_energy.sum()
    spectrum = S @ weights
    total = spectrum.sum() + eps
    centroid = float((freqs * spectrum).sum() / total)
    flatness = librosa.feature.spectral_flatness(S=S, power=2.0)[0]

    scores: dict[str, float] = {
        "brightness": _score(100 * np.log10(max(centroid, 20) / 20) / 3),
        "hardness": _score(100 * (1 - np.log10(attack_ms) / np.log10(200))),
        "boominess": _score(100 * spectrum[freqs < 150].sum() / total),
        "sharpness": _score(100 * spectrum[freqs > 5000].sum() / total),
        "noisiness": _score(100 + 100 / 60 * 10 * np.log10(float((flatness * weights).sum()) + eps)),
        "centroid_hz": centroid,
        "attack_ms": attack_ms,
        "peak_db": 20 * np.log10(float(np.max(np.abs(y))) + eps),
        "active_duration_s": (s1 - s0) / sr,
        "loudness_db": loudness,
        "loudness_max_db": loud_max,
        "end_level_db": bnd.end_level_db,
        "ends_abruptly": float(bnd.ends_abruptly),
    }
    if not bnd.ends_abruptly:
        below = np.nonzero(env_db[bnd.peak_i:bnd.end_i + 1] < bnd.peak_db - 40)[0]
        scores["decay_s"] = (below[0] if below.size else bnd.end_i - bnd.peak_i) * hop / sr

    attack_end_s = bnd.t(bnd.peak_i, sr) + 0.02
    scores.update(_tonal(y, sr, attack_end_s, max(attack_end_s, s1 / sr)))

    if y.size / sr >= 4:
        tempo, _ = librosa.beat.beat_track(y=y, sr=sr)
        scores["tempo"] = float(np.atleast_1d(tempo)[0])
    return {k: float(v) for k, v in scores.items()}, f"librosa {librosa.__version__} / {SOURCE_VERSION}"
