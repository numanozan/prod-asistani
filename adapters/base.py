"""Tüm üretici adaptörlerinin uyduğu ortak arayüz."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class GenerationError(RuntimeError):
    """Adaptör ses üretemediğinde fırlatılır (mesaj kullanıcıya gösterilir)."""


@dataclass
class GenerationRequest:
    prompt: str
    duration_seconds: float | None = None  # None: adaptör/model karar verir
    loop: bool = False
    prompt_influence: float | None = None  # 0-1, adaptör desteklemiyorsa yok sayılır


@dataclass
class GenerationResult:
    audio: bytes
    extension: str  # "wav"
    model: str
    license: str
    params: dict[str, Any] = field(default_factory=dict)  # API'ye giden gerçek parametreler
    plan: str | None = None  # "free" / "paid"; ücretli bir servis değilse None


class SoundGenerator(Protocol):
    name: str

    def generate(self, request: GenerationRequest) -> GenerationResult: ...
