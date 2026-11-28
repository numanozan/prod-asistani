"""Değiştirilebilir üretici adaptörleri. Hub sadece `base.SoundGenerator` arayüzünü bilir."""

from adapters.base import GenerationError, GenerationRequest, GenerationResult, SoundGenerator

__all__ = ["GenerationError", "GenerationRequest", "GenerationResult", "SoundGenerator"]
