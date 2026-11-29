"""Mix analizi: Track Tool'un WAV sekmesinin (docs/legacy/track-tool.html, wav.js) Python'a taşınmış hali.

Hesaplama mantığı Track Tool'la aynıdır (aynı bantlar, aynı 1 sn kareler, aynı bölümleme ve
karşılaştırma). Standarttan sapan yerlerde standart kullanılır (STANDARD_NOTES):
  - Mono dosya: Track Tool mono'yu iki kanal sayıyordu (+3 dB LUFS). Burada BS.1770: tek kanal.
  - Max short-term: Track Tool 3 sn pencereyi 1 sn adımla kaydırıyordu; burada 100 ms adım
    (EBU Tech 3341, en az 10 Hz). Track Tool'un değeri JSON'da `max_short_term_1s_hop`.
  - True peak: Track Tool 16 tap sinc ile 4x, sadece tepeye yakın örnek çiftlerinde. Burada tüm
    sinyal 4x polifaz FIR (scipy.signal.resample_poly) ile, BS.1770-4 Ek 2.
  - Örnekleme hızı: Track Tool tarayıcıda decode ettiği için ses kartı hızına (çoğunlukla 48 kHz)
    çeviriyordu; burada dosyanın kendi hızı.

Metrikler (Track Tool tanımları):
  integrated   BS.1770-4: 400 ms bloklar, 100 ms adım, mutlak kapı -70 LUFS, göreli kapı -10 LU
  max_momentary 400 ms, max_short_term 3 sn; LRA (EBU Tech 3342: 3 sn, 1 sn adım, -70 / -20 LU,
               %10-%95 arası)
  sample_peak, true_peak (dBTP), PLR = true peak - integrated
  1 sn kareler: rms (L ve R ortalaması), peak, crest = peak - rms, low_crest (<120 Hz mid),
               corr = L/R korelasyonu, sm = side/mid enerji oranı dB, sm_low = 120 Hz altında S/M
               (4. derece Butterworth alçak geçiren, L ve R ayrı)
  Bantlar: mid (L+R)/2 sinyali, 4096 örnek Hann pencere, kare başına ortalama güç.
           bands = mutlak (dB), bands_n = 7 bandın toplamına göre (dB)
  Bölümler: ortalanmış 3 sn LUFS eğrisinden high / mid / low (sadece enerji seviyesi), en az 8 sn,
           sınırlar 100 ms adımla düzeltilir, BPM güvenilirse bar'a yuvarlanır.
  BPM: 120 Hz altı zarfının otokorelasyonu, 120-170 aralığı.
Referans karşılaştırması: fark = mix - referans. Referans, mix'in integrated LUFS'una eşitlenir
(kazanç sadece seviye metriklerine eklenir); loudness metrikleri ham gösterilir.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal

BANDS = [("sub", 20, 60), ("bass", 60, 120), ("lowmid", 120, 300), ("mid", 300, 1000),
         ("himid", 1000, 4000), ("pres", 4000, 8000), ("air", 8000, 20000)]
BN = [b[0] for b in BANDS]
LOW_HZ = 120
FLOOR = -120.0
FFT = 4096
LK = -0.691
TP_OVERSAMPLE = 4
AUDIO_EXTS = {".wav", ".aif", ".aiff", ".flac", ".mp3"}

STANDARD_NOTES = [
    "Mono dosya BS.1770'e göre tek kanal (Track Tool +3 dB sayıyordu).",
    "Max short-term 100 ms adımla (Track Tool 1 sn adım; o değer JSON'da).",
    "True peak tüm sinyalde 4x polifaz FIR (Track Tool sadece tepe yakını, 16 tap).",
    "Dosyanın kendi örnekleme hızı kullanılır (Track Tool tarayıcıda 48 kHz'e çeviriyordu).",
]


def dbp(x):
    """Güç -> dB, FLOOR'da kırpılır (skaler ya da dizi)."""
    x = np.asarray(x, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(x > 0, np.maximum(FLOOR, 10 * np.log10(np.where(x > 0, x, 1))), FLOOR)
    return float(out) if out.ndim == 0 else out


def dba(x):
    """Genlik -> dB, FLOOR'da kırpılır."""
    x = np.asarray(x, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(x > 0, np.maximum(FLOOR, 20 * np.log10(np.where(x > 0, x, 1))), FLOOR)
    return float(out) if out.ndim == 0 else out


def _lufs(e: float) -> float:
    return LK + 10 * math.log10(e) if e > 0 else -math.inf


def _jround(x: float) -> int:
    """JavaScript Math.round (Python'un round'u çiftlere yuvarlar)."""
    return int(math.floor(x + 0.5))


# --- dosya okuma -----------------------------------------------------------------------------

def load_audio(path: Path) -> tuple[np.ndarray, int]:
    """(kanal, örnek) float32 ve örnekleme hızı. WAV/AIFF/FLAC/MP3 libsndfile ile; olmazsa librosa."""
    try:
        import soundfile as sf
        data, fs = sf.read(str(path), dtype="float32", always_2d=True)
        x = data.T
    except Exception as e:  # libsndfile açamadıysa (eski MP3 vb.) librosa/audioread dene
        try:
            import librosa
            y, fs = librosa.load(str(path), sr=None, mono=False)
            x = np.atleast_2d(y).astype(np.float32)
        except Exception as e2:
            raise ValueError(f"{path.name} okunamadı: {e} / {e2}") from None
    if x.shape[0] > 2:
        x = x[:2]
    if x.shape[1] == 0:
        raise ValueError(f"{path.name} boş.")
    return np.ascontiguousarray(x), int(fs)


# --- filtreler -------------------------------------------------------------------------------

def k_weighting_sos(fs: float) -> np.ndarray:
    """BS.1770-4 K ağırlığı, örnekleme hızına göre türetilmiş (Track Tool kCoefs ile aynı)."""
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = math.tan(math.pi * f0 / fs)
    Vh = 10 ** (G / 20)
    Vb = Vh ** 0.4996667741545416
    a0 = 1 + K / Q + K * K
    s = [(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0,
         1.0, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    f0, Q = 38.13547087602444, 0.5003270373238773
    K = math.tan(math.pi * f0 / fs)
    a0 = 1 + K / Q + K * K
    h = [1.0, -2.0, 1.0, 1.0, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    return np.array([s, h])


def lowpass_sos(fs: float, fc: float = LOW_HZ) -> np.ndarray:
    """4. derece Butterworth (iki RBJ biquad, Q 0.5412 ve 1.3066), Track Tool ile aynı."""
    rows = []
    for Q in (0.5411961, 1.3065630):
        w = 2 * math.pi * fc / fs
        c, al = math.cos(w), math.sin(w) / (2 * Q)
        a0 = 1 + al
        rows.append([(1 - c) / 2 / a0, (1 - c) / a0, (1 - c) / 2 / a0, 1.0, -2 * c / a0, (1 - al) / a0])
    return np.array(rows)


def true_peak(chs: list[np.ndarray], spk: float, chunk: int = 1 << 20) -> float:
    """4x oversampling true peak (doğrusal genlik). Parçalar 64 örnek bindirmeyle işlenir."""
    best = spk
    pad = 64
    for x in chs:
        n = len(x)
        for a in range(0, n, chunk):
            lo, hi = max(0, a - pad), min(n, a + chunk + pad)
            seg = x[lo:hi].astype(np.float64)
            if np.max(np.abs(seg)) < 0.25 * spk:  # bu parça tepeden 12 dB aşağıda: aşamaz
                continue
            up = signal.resample_poly(seg, TP_OVERSAMPLE, 1)
            core = up[(a - lo) * TP_OVERSAMPLE:(a - lo + min(chunk, n - a)) * TP_OVERSAMPLE]
            if core.size:
                best = max(best, float(np.max(np.abs(core))))
    return best


# --- tempo -----------------------------------------------------------------------------------

def estimate_bpm(env: np.ndarray, rate: float, lo: float = 120, hi: float = 170) -> tuple[float | None, float]:
    n = len(env)
    if n < rate * 8:
        return None, 0.0
    d = np.zeros(n)
    v = np.diff(env.astype(np.float64))
    d[1:] = np.where(v > 0, v, 0)
    d -= d.mean()
    max_lag = math.ceil(8 * rate * 60 / lo) + 3
    full = signal.fftconvolve(d, d[::-1])
    lags = np.arange(max_lag + 1)
    acf = full[n - 1:n - 1 + max_lag + 1] * (n / (n - lags))
    if not acf[0] > 0:
        return None, 0.0

    def score(bpms: np.ndarray) -> np.ndarray:
        L = rate * 60 / bpms
        s = np.zeros_like(bpms)
        for m in (1, 2, 4, 8):
            x = m * L
            i = np.floor(x).astype(int)
            f = x - i
            s += (acf[i] * (1 - f) + acf[i + 1] * f) / acf[0]
        return s / 4

    coarse = np.arange(lo, hi + 1e-9, 0.25)
    cs = score(coarse)
    bb, best = coarse[int(np.argmax(cs))], float(cs.max())
    fine = np.arange(bb - 0.5, bb + 0.5 + 1e-9, 0.02)
    fs_ = score(fine)
    rb, rbs = bb, best
    if fs_.max() > best:
        rb, rbs = fine[int(np.argmax(fs_))], float(fs_.max())
    conf = max(0.0, min(1.0, rbs - float(cs.mean())))
    return round(float(rb) * 100) / 100, conf


# --- analiz ----------------------------------------------------------------------------------

def analyze(x: np.ndarray, fs: int) -> dict[str, Any]:
    """Track Tool analyze() karşılığı. x: (kanal, örnek)."""
    mono = x.shape[0] == 1
    L = x[0]
    R = x[0] if mono else x[1]
    n = len(L)
    N, SB = _jround(fs), _jround(fs * 0.1)
    sub_rate = fs / SB
    n_frames = n // N

    spk = float(max(np.max(np.abs(L)), 0 if mono else np.max(np.abs(R))))

    # K ağırlıklı enerji, 100 ms alt bloklar (kanal toplamı; mono = tek kanal)
    k = k_weighting_sos(fs)
    kl = signal.sosfilt(k, L.astype(np.float64))
    e = kl * kl
    del kl
    if not mono:
        kr = signal.sosfilt(k, R.astype(np.float64))
        e += kr * kr
        del kr
    nsub = n // SB
    msub = e[:nsub * SB].reshape(nsub, SB).mean(axis=1)
    del e

    # 120 Hz altı L ve R
    lp = lowpass_sos(fs)
    ll = signal.sosfilt(lp, L.astype(np.float64))
    lr = ll if mono else signal.sosfilt(lp, R.astype(np.float64))
    lm = (ll + lr) * 0.5
    ls = (ll - lr) * 0.5
    del ll, lr

    Ld, Rd = L.astype(np.float64), R.astype(np.float64)
    m = (Ld + Rd) * 0.5
    s = (Ld - Rd) * 0.5
    tot_m, tot_s = float(np.dot(m, m)), float(np.dot(s, s))
    tot_lm, tot_ls = float(np.dot(lm, lm)), float(np.dot(ls, ls))

    fr: dict[str, Any] = {"n": n_frames}
    if n_frames:
        cut = n_frames * N
        rs = lambda a: a[:cut].reshape(n_frames, N)  # noqa: E731
        Lf, Rf, Mf, Sf, LMf, LSf = rs(Ld), rs(Rd), rs(m), rs(s), rs(lm), rs(ls)
        sLL, sRR, sLR = (Lf * Lf).sum(1), (Rf * Rf).sum(1), (Lf * Rf).sum(1)
        sMM, sSS = (Mf * Mf).sum(1), (Sf * Sf).sum(1)
        lMM, lSS = (LMf * LMf).sum(1), (LSf * LSf).sum(1)
        pk = np.maximum(np.abs(Lf).max(1), np.abs(Rf).max(1))
        lpk = np.abs(LMf).max(1)
        fr["rms"] = dba(np.sqrt((sLL + sRR) / (2 * N)))
        fr["peak"] = dba(pk)
        fr["crest"] = fr["peak"] - fr["rms"]
        den = np.sqrt(sLL * sRR)
        fr["corr"] = np.where(den > 0, sLR / np.where(den > 0, den, 1), 0.0)
        fr["sm"] = np.where(sMM > 0, dbp(sSS / np.where(sMM > 0, sMM, 1)), FLOOR)
        fr["sm_low"] = np.where(lMM > 0, dbp(lSS / np.where(lMM > 0, lMM, 1)), FLOOR)
        fr["low_crest"] = np.where(lMM > 0, dba(lpk) - dba(np.sqrt(lMM / N)), 0.0)
        fr["bands"] = _frame_bands(Mf, fs)
    else:
        for key in ("rms", "peak", "crest", "corr", "sm", "sm_low", "low_crest"):
            fr[key] = np.zeros(0)
        fr["bands"] = np.zeros((len(BANDS), 0))

    # tempo zarfı: 120 Hz altı mid, 8 ms
    H = max(1, _jround(fs * 0.008))
    ne = n // H
    env = np.sqrt((lm[:ne * H].reshape(ne, H) ** 2).mean(axis=1)) if ne else np.zeros(0)
    del lm, ls, m, s

    # loudness (100 ms alt bloklardan)
    P = np.concatenate([[0.0], np.cumsum(msub)])
    zs = (P[4:] - P[:-4]) / 4 if nsub >= 4 else np.zeros(0)
    pos = zs[zs > 0]
    m_max = _lufs(float(pos.max())) if pos.size else -math.inf
    abs_thr = 10 ** ((-70 - LK) / 10)
    g1 = zs[zs > abs_thr]
    integrated = -math.inf
    if g1.size:
        rel_thr = g1.mean() * 0.1
        g2 = zs[(zs > abs_thr) & (zs > rel_thr)]
        if g2.size:
            integrated = _lufs(float(g2.mean()))
    st_all = (P[30:] - P[:-30]) / 30 if nsub >= 30 else np.zeros(0)   # 100 ms adım
    st_1s = st_all[::10]                                               # Track Tool: 1 sn adım
    st_v = np.array([_lufs(float(z)) for z in st_1s])
    max_short = _lufs(float(st_all.max())) if st_all.size and st_all.max() > 0 else -math.inf
    max_short_1s = float(st_v.max()) if st_v.size else -math.inf
    lra = 0.0
    v70 = st_v[st_v > -70]
    if v70.size > 1:
        rel = _lufs(float(np.mean(10 ** ((v70 - LK) / 10)))) - 20
        v = np.sort(v70[v70 > rel])
        if v.size > 1:
            lra = _pct(v, 0.95) - _pct(v, 0.10)
    # kare başına ortalanmış 3 sn LUFS
    lufs_s = np.full(n_frames, FLOOR)
    for i in range(n_frames):
        c = (i + 0.5) * sub_rate
        j0, j1 = max(0, _jround(c - 15)), min(nsub, _jround(c + 15))
        if j1 > j0:
            val = _lufs(float((P[j1] - P[j0]) / (j1 - j0)))
            lufs_s[i] = val if math.isfinite(val) else FLOOR
    fr["lufs_s"] = lufs_s

    tp = true_peak([L] if mono else [L, R], spk)
    try:
        bpm, conf = estimate_bpm(env, fs / H)
    except Exception:
        bpm, conf = None, 0.0

    return {
        "fs": fs, "duration": n / fs, "length": n, "channels": 1 if mono else 2,
        "integrated": integrated, "lra": lra, "max_short": max_short, "max_short_1s": max_short_1s,
        "max_momentary": m_max, "sample_peak": dba(spk), "true_peak": dba(tp),
        "sub": msub, "sub_rate": sub_rate, "frames": fr,
        "side_mid": dbp(tot_s / tot_m) if tot_m > 0 else FLOOR,
        "side_mid_low": dbp(tot_ls / tot_lm) if tot_lm > 0 else FLOOR,
        "bpm": bpm, "bpm_confidence": conf, "bpm_source": "auto",
    }


def _frame_bands(Mf: np.ndarray, fs: int, block: int = 32) -> np.ndarray:
    """Kare başına bant gücü (dB): örtüşmesiz Hann pencereler, ortalama güç (Track Tool bandPowers)."""
    n_frames, N = Mf.shape
    nW = N // FFT
    out = np.full((len(BANDS), n_frames), FLOOR)
    if nW == 0:
        return out
    win = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(FFT) / FFT)
    sc = 2 / (FFT * FFT * 0.375)
    ranges = [(max(1, math.ceil(lo * FFT / fs)), min(FFT // 2 - 1, math.ceil(hi * FFT / fs) - 1))
              for _, lo, hi in BANDS]
    for a in range(0, n_frames, block):
        w = Mf[a:a + block, :nW * FFT].reshape(-1, nW, FFT) * win
        p = np.abs(np.fft.rfft(w, axis=-1)) ** 2 * sc
        for b, (k0, k1) in enumerate(ranges):
            bp = p[..., k0:k1 + 1].sum(-1).mean(-1) if k1 >= k0 else np.zeros(p.shape[0])
            out[b, a:a + block] = dbp(bp)
    return out


def _pct(sorted_v: np.ndarray, p: float) -> float:
    x = p * (len(sorted_v) - 1)
    i = int(math.floor(x))
    f = x - i
    return float(sorted_v[i] * (1 - f) + sorted_v[min(i + 1, len(sorted_v) - 1)] * f)


# --- zaman aralıkları için istatistik ----------------------------------------------------------

def stats_for(res: dict, ranges: list[tuple[float, float]]) -> dict | None:
    """Kare i, merkezi (i+0.5) aralıktaysa dahil. lufs = alt blokların kapısız ortalaması."""
    F = res["frames"]
    idx: list[int] = []
    sub_sum, sub_n, dur = 0.0, 0, 0.0
    for s, e in ranges:
        i0, i1 = max(0, math.ceil(s - 0.5)), min(F["n"], math.ceil(e - 0.5))
        idx.extend(range(i0, i1))
        j0, j1 = max(0, _jround(s * res["sub_rate"])), min(len(res["sub"]), _jround(e * res["sub_rate"]))
        if j1 > j0:
            sub_sum += float(res["sub"][j0:j1].sum())
        sub_n += max(0, j1 - j0)
        dur += max(0.0, e - s)
    if not idx:
        return None
    ix = np.array(idx)
    bp = (10 ** (F["bands"][:, ix] / 10)).mean(axis=1)
    tot = float(bp.sum())
    mean = lambda k: float(F[k][ix].mean())  # noqa: E731
    return {
        "dur": dur, "frames": len(idx),
        "lufs": (LK + 10 * math.log10(sub_sum / sub_n) if sub_sum > 0 else -math.inf) if sub_n else math.nan,
        "rms": mean("rms"), "peak": mean("peak"), "peak_max": float(F["peak"][ix].max()),
        "crest": mean("crest"), "low_crest": mean("low_crest"), "corr": mean("corr"),
        "sm": mean("sm"), "sm_low": mean("sm_low"), "total": dbp(tot),
        "bands": {BN[b]: dbp(bp[b]) for b in range(len(BN))},
        "bands_n": {BN[b]: dbp(bp[b] / tot) if tot > 0 else FLOOR for b in range(len(BN))},
    }


# --- bölümleme -------------------------------------------------------------------------------

def segment(res: dict, min_len: int = 8, smooth: int = 3, min_conf: float = 0.1,
            offset: float = 0.0) -> list[dict]:
    F, dur = res["frames"], res["duration"]
    n = F["n"]
    bpm = res["bpm"] if res["bpm"] and (res["bpm_source"] == "manual"
                                        or res["bpm_confidence"] >= min_conf) else None
    bar = 240 / bpm if bpm else 0.0

    def whole() -> list[dict]:
        return [{"start": 0.0, "end": dur, "kind": "high",
                 "bars": round(dur / bar * 10) / 10 if bar else None,
                 "stats": stats_for(res, [(0, dur)])}]

    if n < 2:
        return whole()
    xs = np.maximum(F["lufs_s"], -70)
    half = smooth >> 1
    x = np.array([xs[max(0, i - half):min(n, i + half + 1)].mean() for i in range(n)])
    sv = np.sort(x[x > -69.9])
    if not sv.size:
        return whole()
    p10, p90 = _pct(sv, 0.10), _pct(sv, 0.90)
    rng = p90 - p10
    if rng < 3:
        return whole()
    hi_t, lo_t = p90 - 0.25 * rng, p10 + 0.25 * rng
    runs: list[dict] = []
    for i in range(n):
        k = "high" if x[i] >= hi_t else ("low" if x[i] <= lo_t else "mid")
        if runs and runs[-1]["k"] == k:
            runs[-1]["b"] = i + 1
        else:
            runs.append({"k": k, "a": i, "b": i + 1})
    while len(runs) >= 2:
        mi, ml = -1, math.inf
        for i, r in enumerate(runs):
            ln = r["b"] - r["a"]
            if ln < min_len and ln < ml:
                ml, mi = ln, i
        if mi < 0:
            break
        if mi == 0:
            t = 1
        elif mi == len(runs) - 1:
            t = mi - 1
        else:
            left, right = runs[mi - 1], runs[mi + 1]
            t = mi - 1 if (left["b"] - left["a"]) >= (right["b"] - right["a"]) else mi + 1
        runs[t]["a"] = min(runs[t]["a"], runs[mi]["a"])
        runs[t]["b"] = max(runs[t]["b"], runs[mi]["b"])
        runs.pop(mi)
        merged: list[dict] = []
        for q in runs:
            if merged and merged[-1]["k"] == q["k"]:
                merged[-1]["b"] = q["b"]
            else:
                merged.append(q)
        runs = merged
    # sınırları 100 ms adımlı basamak dedektörüyle düzelt (3 sn pencerenin yaydığını geri alır)
    sdb = np.maximum(-100, dbp(res["sub"]))
    cs = np.concatenate([[0.0], np.cumsum(sdb)])
    W2, R5 = _jround(2 * res["sub_rate"]), _jround(5 * res["sub_rate"])
    for i in range(len(runs) - 1):
        c = _jround(runs[i]["b"] * res["sub_rate"])
        best_j, best_v = c, -1.0
        for j in range(max(W2, c - R5), min(len(sdb) - W2, c + R5) + 1):
            v = abs((cs[j] - cs[j - W2]) - (cs[j + W2] - cs[j]))
            if v > best_v:
                best_v, best_j = v, j
        runs[i]["t"] = best_j / res["sub_rate"]
    secs: list[dict] = []
    prev = 0.0
    for i, r in enumerate(runs):
        last = i == len(runs) - 1
        end = dur if last else r["t"]
        if bar and not last:
            end = _jround((end - offset) / bar) * bar + offset
        if not last and (end <= prev + 1e-6 or end >= dur - 1e-6):
            continue
        secs.append({"start": prev, "end": end, "kind": r["k"]})
        prev = end
    if not secs:
        return whole()
    for s_ in secs:
        s_["bars"] = round((s_["end"] - s_["start"]) / bar * 10) / 10 if bar else None
        s_["stats"] = stats_for(res, [(s_["start"], s_["end"])])
    return secs


# --- karşılaştırma ---------------------------------------------------------------------------

DIFF_KEYS = ["lufs", "rms", "crest", "low_crest", "corr", "sm", "sm_low"]
LEVEL_KEYS = ["lufs", "rms", "peak", "peak_max", "total"]  # referans kazancı bunlara eklenir


def shift_stats(st: dict | None, gain_db: float) -> dict | None:
    """Referansa gain_db kazanç uygulanmış gibi: seviye metrikleri ve mutlak bantlar kayar."""
    if st is None:
        return None
    out = dict(st)
    for k in LEVEL_KEYS:
        out[k] = st[k] + gain_db
    out["bands"] = {b: v + gain_db for b, v in st["bands"].items()}
    return out


def compare(a: dict, b: dict, secs_a: list[dict], secs_b: list[dict], gain_b: float) -> dict:
    """Track Tool compare(): tüm parça ve high/mid/low bölümleri; fark = a - b (b kazançlı)."""
    out: dict[str, Any] = {}
    for kind in (None, "high", "mid", "low"):
        key = kind or "all"
        ra = [(s["start"], s["end"]) for s in secs_a if not kind or s["kind"] == kind]
        rb = [(s["start"], s["end"]) for s in secs_b if not kind or s["kind"] == kind]
        sa = stats_for(a, ra) if ra else None
        sb = shift_stats(stats_for(b, rb), gain_b) if rb else None
        if not sa or not sb:
            out[key] = None
            continue
        diff = {k: sa[k] - sb[k] for k in DIFF_KEYS}
        diff["bands"] = {n: sa["bands"][n] - sb["bands"][n] for n in BN}
        diff["bands_n"] = {n: sa["bands_n"][n] - sb["bands_n"][n] for n in BN}
        out[key] = {"a": sa, "b": sb, "diff": diff}
    return out


def summary(res: dict, secs: list[dict]) -> dict:
    """Dosya başına özet (JSON ve tablo için)."""
    tp, il = res["true_peak"], res["integrated"]
    all_st = stats_for(res, [(0, res["duration"])])
    high = [(s["start"], s["end"]) for s in secs if s["kind"] == "high"]
    return {
        "duration_s": res["duration"], "sample_rate": res["fs"], "channels": res["channels"],
        "integrated_lufs": il, "max_short_term_lufs": res["max_short"],
        "max_short_term_1s_hop": res["max_short_1s"], "max_momentary_lufs": res["max_momentary"],
        "lra_lu": res["lra"], "sample_peak_dbfs": res["sample_peak"], "true_peak_dbtp": tp,
        "plr_db": tp - il if math.isfinite(il) else None,
        "bpm": res["bpm"], "bpm_confidence": res["bpm_confidence"],
        "side_mid_db": res["side_mid"], "side_mid_low_db": res["side_mid_low"],
        "stats_all": all_st, "stats_high": stats_for(res, high) if high else None,
        "sections": [{k: v for k, v in s.items()} for s in secs],
    }
