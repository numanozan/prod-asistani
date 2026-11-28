"""Prod Asistanı MCP hub."""

from __future__ import annotations

import os
from datetime import datetime

from mcp.server.mcpserver import MCPServer

from adapters.base import GenerationError, GenerationRequest, SoundGenerator
from adapters.elevenlabs_sfx import ElevenLabsSFX
from hub import library


def _load_env() -> None:
    """Proje kökündeki .env dosyasını oku (zaten tanımlı değişkenleri ezmez)."""
    env = library.ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env()

# Takılabilir üreticiler. Yeni adaptör = buraya bir satır.
GENERATORS: dict[str, SoundGenerator] = {
    "elevenlabs_sfx": ElevenLabsSFX(),
}
DEFAULT_GENERATOR = "elevenlabs_sfx"

mcp = MCPServer("prod-asistani")


@mcp.tool()
def ping() -> str:
    """Hub'ın ayakta olduğunu doğrular."""
    return f"pong - prod-asistani hub çalışıyor ({datetime.now():%Y-%m-%d %H:%M:%S})"


@mcp.tool()
def generate_sound(
    prompt: str,
    category: str,
    tags: list[str] | None = None,
    duration_seconds: float | None = None,
    loop: bool = False,
    prompt_influence: float | None = None,
    generator: str = DEFAULT_GENERATOR,
) -> dict:
    """Metinden ses üretir, WAV'ı library/<category>/ altına koyar ve veritabanına yazar.

    prompt: İngilizce, somut tarif (ör. "tight metallic ride cymbal, dry, one shot").
    category: rules/tags.json içindeki kategorilerden biri (kick, ride, hat, fx ...).
    tags: serbest etiketler (ör. ["metallic", "dry", "schranz"]).
    duration_seconds: 0.5-30. Boş bırakılırsa model karar verir. ElevenLabs'te süre
        belirtmek saniye başına kredi harcar.
    loop: kesintisiz döngü olarak üret.
    prompt_influence: 0-1, yüksek değer prompt'a daha sadık ve daha az varyasyonlu.
    generator: kullanılacak adaptör (şimdilik sadece "elevenlabs_sfx").
    """
    gen = GENERATORS.get(generator)
    if gen is None:
        return {"ok": False, "error": f"Bilinmeyen üretici: {generator}. Var olanlar: {list(GENERATORS)}"}
    req = GenerationRequest(prompt=prompt, duration_seconds=duration_seconds, loop=loop,
                            prompt_influence=prompt_influence)
    try:
        result = gen.generate(req)
        saved = library.save(result, prompt=prompt, adapter=gen.name, category=category,
                             tags=(tags or []) + (["loopable"] if loop else []))
    except (GenerationError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    return {
        "ok": True,
        "id": saved.id,
        "path": str(saved.path),
        "category": saved.category,
        "tags": saved.tags,
        "duration_s": round(saved.duration_s, 2) if saved.duration_s else None,
        "model": result.model,
    }


@mcp.tool()
def search_library(
    text: str | None = None,
    tags: list[str] | None = None,
    category: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """Kütüphanede ara. text prompt içinde geçer, tags hepsi eşleşmeli. Boş çağrı = son sesler."""
    return library.search(text=text, tags=tags, category=category, limit=limit)


@mcp.tool()
def list_tag_rules() -> dict:
    """Geçerli kategorileri ve önerilen tag'leri döndürür (rules/tags.json)."""
    rules = library.load_rules()
    return {"categories": rules["categories"], "suggested_tags": rules["suggested_tags"]}


def main() -> None:
    mcp.run()  # stdio


if __name__ == "__main__":
    main()
