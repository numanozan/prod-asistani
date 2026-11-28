"""ElevenLabs Sound Effects API adaptörü.

Doküman: https://elevenlabs.io/docs/api-reference/text-to-sound-effects/convert
Not: süre belirtilince saniye başına kredi harcanır (dokümana göre 40 kredi/sn).
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from adapters.base import GenerationError, GenerationRequest, GenerationResult

API_URL = "https://api.elevenlabs.io/v1/sound-generation"
DEFAULT_MODEL = "eleven_text_to_sound_v3"
# 48 kHz WAV: dokümana göre 44.1 kHz formatları Pro plan istiyor, 48 kHz istemiyor.
DEFAULT_OUTPUT_FORMAT = "wav_48000"
LICENSE = "ElevenLabs SFX - kullanım hakkı hesabın plan koşullarına bağlı"


class ElevenLabsSFX:
    name = "elevenlabs_sfx"

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 output_format: str | None = None, timeout: float = 120.0) -> None:
        self.api_key = api_key or os.environ.get("ELEVENLABS_API_KEY", "")
        self.model = model or os.environ.get("ELEVENLABS_SFX_MODEL") or DEFAULT_MODEL
        self.output_format = (output_format or os.environ.get("ELEVENLABS_SFX_FORMAT")
                              or DEFAULT_OUTPUT_FORMAT)
        self.timeout = timeout

    @property
    def plan(self) -> str:
        """Hesap planı .env'deki ELEVENLABS_PLAN'dan okunur (free / paid)."""
        return os.environ.get("ELEVENLABS_PLAN", "").strip().lower()

    def generate(self, request: GenerationRequest) -> GenerationResult:
        if not self.api_key:
            raise GenerationError("ELEVENLABS_API_KEY yok. Proje klasöründeki .env dosyasına ekle.")
        if self.plan not in ("free", "paid"):
            raise GenerationError("ELEVENLABS_PLAN .env'de 'free' ya da 'paid' olmalı.")
        if not self.output_format.startswith("wav_"):
            raise GenerationError(f"Kütüphane WAV bekliyor, format: {self.output_format}")

        body: dict = {"text": request.prompt, "model_id": self.model, "loop": request.loop}
        if request.duration_seconds is not None:
            if not 0.5 <= request.duration_seconds <= 30:
                raise GenerationError("duration_seconds 0.5 ile 30 arasında olmalı.")
            body["duration_seconds"] = request.duration_seconds
        if request.prompt_influence is not None:
            if not 0 <= request.prompt_influence <= 1:
                raise GenerationError("prompt_influence 0 ile 1 arasında olmalı.")
            body["prompt_influence"] = request.prompt_influence

        req = urllib.request.Request(
            f"{API_URL}?output_format={self.output_format}",
            data=json.dumps(body).encode("utf-8"),
            headers={"xi-api-key": self.api_key, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                audio = resp.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500]
            raise GenerationError(f"ElevenLabs HTTP {e.code}: {detail}") from None
        except urllib.error.URLError as e:
            raise GenerationError(f"ElevenLabs'a ulaşılamadı: {e.reason}") from None

        if audio[:4] != b"RIFF":
            raise GenerationError("ElevenLabs WAV dışında bir şey döndürdü.")

        return GenerationResult(
            audio=audio,
            extension="wav",
            model=self.model,
            license=LICENSE,
            params={**body, "output_format": self.output_format},
            plan=self.plan,
        )
