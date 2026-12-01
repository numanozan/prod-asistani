"""ElevenLabs Audio Isolation (Voice Isolator) adaptörü: sesten vokali/konuşmayı ayırır.

Doküman (2026-12-01 okundu):
  https://elevenlabs.io/docs/api-reference/audio-isolation/convert
  https://elevenlabs.io/docs/overview/capabilities/voice-isolator
- POST /v1/audio-isolation, multipart: `audio` (dosya), `file_format` ("other" ya da
  "pcm_s16le_16" = 16 kHz mono ham PCM; biz hep "other" ile WAV gönderiyoruz).
- Girdi: AAC, AIFF, OGG, MP3, OPUS, WAV, FLAC, M4A (+ video). En fazla 500 MB ve 1 saat;
  en az 4.6 sn (dokümanda yok, API hatasından).
- Maliyet: dakika başına 1000 kredi (docs "1000 characters per minute", pricing "1,000 per minute").
- Çıktı formatı dokümanda yazmıyor; hub gelen sesi çözüp 16-bit WAV'a çevirir.
- Doküman: "Not specifically optimized for isolating vocals from music." Şarkıdan vokal için
  stem ayırma (elevenlabs_music.separate_stems) da denenebilir.
"""

from __future__ import annotations

from pathlib import Path

from adapters import elevenlabs_common as el
from adapters.base import GenerationError, GenerationResult
from hub import audio

MODEL = "voice_isolator"  # API model id vermiyor
INPUT_EXTS = {".aac", ".aif", ".aiff", ".ogg", ".mp3", ".opus", ".wav", ".flac", ".m4a"}
MAX_BYTES = 500 * 1024 * 1024
MAX_SECONDS = 3600
MIN_SECONDS = 4.6  # dokümanda yok; API 400 invalid_audio_duration (2026-12-01)
CREDITS_PER_MIN = 1000
LICENSE = "ElevenLabs Voice Isolator - çıktının hakkı kaynak kaydın hakkına bağlı"


class ElevenLabsIsolation:
    name = "elevenlabs_isolation"

    def prepare(self, path: Path, start_s: float | None, end_s: float | None) -> tuple[bytes, str, float]:
        """Gönderilecek veriyi hazırlar (kaynak dosya sadece okunur). Dönen: (veri, ad, süre)."""
        if start_s is not None or end_s is not None or path.suffix.lower() not in INPUT_EXTS:
            data, dur = audio.read_range_wav16(path, start_s, end_s)
            return data, path.stem + ".wav", dur
        dur = audio.duration_of(path)
        return path.read_bytes(), path.name, dur

    def isolate(self, path: Path, start_s: float | None = None,
                end_s: float | None = None) -> GenerationResult:
        plan = el.plan()
        data, fname, dur = self.prepare(path, start_s, end_s)
        if len(data) > MAX_BYTES:
            raise GenerationError(f"Gönderilecek veri 500 MB'ı aşıyor ({len(data) / 2**20:.0f} MB); "
                                  "start/end ile kısalt.")
        if dur < MIN_SECONDS:
            raise GenerationError(f"Ses {dur:.2f} sn; Voice Isolator en az {MIN_SECONDS} sn istiyor.")
        if dur > MAX_SECONDS:
            raise GenerationError(f"Süre 1 saati aşıyor ({dur / 60:.0f} dk); start/end ile kısalt.")
        resp = el.post("/v1/audio-isolation", files={"audio": (fname, data, "application/octet-stream")},
                       fields={"file_format": "other"}, timeout=600)
        if not resp.body:
            raise GenerationError("Audio Isolation boş yanıt döndü.")
        wav = audio.to_wav16(resp.body)
        return GenerationResult(
            audio=wav, extension="wav", model=MODEL, license=LICENSE, plan=plan,
            params={"endpoint": "/v1/audio-isolation", "source_file": str(path),
                    "start_s": start_s, "end_s": end_s, "sent_duration_s": round(dur, 3),
                    "estimated_credits": round(dur / 60 * CREDITS_PER_MIN),
                    "response_headers": resp.headers},
        )
