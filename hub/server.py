"""Prod Asistanı MCP hub."""

from __future__ import annotations

import json
import os
from datetime import datetime

import anyio
from mcp.server.mcpserver import Context, MCPServer
from pydantic import ConfigDict

from adapters.base import GenerationError, GenerationRequest, SoundGenerator
from adapters.elevenlabs_sfx import ElevenLabsSFX
from adapters.producer_pal import BridgeError, ProducerPal, safe_set_name
from hub import analysis, library, snapshot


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

# Ableton köprüsü (sadece okuma). Değiştirilebilir adaptör.
BRIDGE = ProducerPal()

# Ses analizi (librosa, hub/analysis.py). None = analiz yok.
ANALYZER: library.Analyzer | None = analysis.analyze_file

mcp = MCPServer("prod-asistani")


@mcp.tool()
def ping() -> str:
    """Hub'ın ayakta olduğunu doğrular."""
    return f"pong - prod-asistani hub çalışıyor ({datetime.now():%Y-%m-%d %H:%M:%S})"


@mcp.tool()
def generate_sound(
    prompt: str,
    category: str,
    name: str,
    tip: str,
    vibes: list[str] | None = None,
    tags: list[str] | None = None,
    bpm: int | None = None,
    duration_seconds: float | None = None,
    prompt_influence: float | None = None,
    generator: str = DEFAULT_GENERATOR,
) -> dict:
    """Metinden ses üretir, library/<category>/<category>_<name>_<NNNN>.wav olarak kaydeder.

    prompt: İngilizce, somut tarif (ör. "tight metallic ride cymbal, dry, one shot").
    category: rules/tags.json kategorilerinden biri (kick, ride, hat, fx ...). Klasörü belirler.
    name: dosya adı için 1-3 kelimelik kısa tanım (ör. "tight metallic"). Prompt'tan türetilmez.
    tip: zorunlu, "oneshot" ya da "loop". "loop" ise kesintisiz döngü olarak üretilir.
    vibes: serbest karakter etiketleri (ör. ["metallic", "dry"]). Sözlükte olmayan kabul edilir,
        uyarı döner.
    tags: vibes ile aynı; ikisi birlikte verilirse birleştirilir.
    bpm: sadece tip="loop" iken.
    duration_seconds: 0.5-30. Boşsa model karar verir. ElevenLabs'te süre belirtmek saniye
        başına kredi harcar.
    prompt_influence: 0-1, yüksek değer prompt'a daha sadık ve daha az varyasyonlu.
    generator: kullanılacak adaptör (şimdilik sadece "elevenlabs_sfx").
    """
    gen = GENERATORS.get(generator)
    if gen is None:
        return {"ok": False, "error": f"Bilinmeyen üretici: {generator}. Var olanlar: {list(GENERATORS)}"}
    try:
        # Önce kurallar: kredi harcamadan hataları yakala.
        check = library.check_tags(category, tip, (vibes or []) + (tags or []), bpm)
        library.short_name(name)
        req = GenerationRequest(prompt=prompt, duration_seconds=duration_seconds,
                                loop=check.tip == "loop", prompt_influence=prompt_influence)
        result = gen.generate(req)
        saved = library.save(result, prompt=prompt, adapter=gen.name, name=name, check=check,
                             analyzer=ANALYZER)
    except (GenerationError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    return {
        "ok": True,
        "id": saved.id,
        "file": saved.path.name,
        "path": str(saved.path),
        "category": saved.category,
        "tags": saved.tags,
        "duration_s": round(saved.duration_s, 2) if saved.duration_s else None,
        "original_duration_s": (round(saved.original_duration_s, 2)
                                if saved.original_duration_s else None),
        "model": result.model,
        "plan": result.plan,
        "features": {k: round(v, 2) for k, v in saved.features.items()},
        "warnings": saved.warnings,
    }


@mcp.tool()
def rate_sound(id: int, rating: int, note: str | None = None) -> dict:
    """Sese 1-5 arası puan ver, istersen not ekle (not verilmezse eski not korunur)."""
    try:
        library.rate(id, rating, note)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "id": id, "rating": rating, "note": note}


@mcp.tool()
def analyze_sound(id: int | None = None, only_missing: bool = True) -> dict:
    """Ses analizini (brightness, hardness, boominess ...) hesaplar ve kaydeder.

    id: tek bir ses. Boşsa tüm kütüphane; only_missing=True iken sadece puanı olmayanlar.
    Analiz yöntemi değişince only_missing=False ile hepsi yeniden hesaplanır.
    """
    if ANALYZER is None:
        return {"ok": False, "error": "Analiz kapalı."}
    ids = [id] if id is not None else library.ids_for_analysis(only_missing)
    done, errors = {}, {}
    for sid in ids:
        try:
            done[sid] = {k: round(v, 2) for k, v in library.analyze(sid, ANALYZER).items()}
        except Exception as e:
            errors[sid] = str(e)
    return {"ok": not errors, "analyzed": done, "errors": errors}


@mcp.tool()
def search_library(
    text: str | None = None,
    tags: list[str] | None = None,
    category: str | None = None,
    tip: str | None = None,
    min_rating: int | None = None,
    sort_by: str = "created",
    descending: bool = True,
    limit: int = 20,
) -> list[dict]:
    """Kütüphanede ara. Boş çağrı = son sesler.

    text: prompt, kısa ad ve notlarda geçer. tags: hepsi eşleşmeli.
    sort_by: "created", "rating", "duration" ya da bir analiz puanı (ör. "brightness",
        "hardness", "warmth"). descending=True en yüksekten başlar.
    Örnek, en parlak ride'lar: category="ride", sort_by="brightness".
    """
    return library.search(text=text, tags=tags, category=category, tip=tip, min_rating=min_rating,
                          sort_by=sort_by, descending=descending, limit=limit)


@mcp.tool()
def list_tag_rules() -> dict:
    """Kategorileri, tip değerlerini, önerilen vibe tag'lerini ve bpm kuralını döndürür."""
    rules = library.load_rules()
    return {k: v for k, v in rules.items() if not k.startswith("_")}


def take_snapshot(detail: str = "key", progress=None) -> tuple[str, str]:
    """Snapshot al, diske yaz, (rapor, dosya yolu) döndür. Test script'i de bunu kullanır."""
    if detail not in snapshot.DETAILS:
        raise ValueError(f"detail şunlardan biri olmalı: {', '.join(snapshot.DETAILS)}")
    snap = BRIDGE.snapshot(with_params=True, progress=progress)
    proj = snap["project"]
    path = snapshot.save(snap, safe_set_name(proj["name"]))
    raw_chars = len(json.dumps(snap["raw"], ensure_ascii=False))
    report = snapshot.compact_report(proj, saved_path=path, raw_chars=raw_chars, detail=detail,
                                     calls=snap["raw"].get("calls"))
    return report, str(path)


@mcp.tool()
async def project_snapshot(ctx: Context, detail: str = "key") -> str:
    """Açık Live set'in tam ama sıkıştırılmış özeti (Producer Pal REST, SADECE OKUMA).

    Tam veri snapshots/<set>/<zaman>.json'a yazılır; sohbete kompakt rapor döner: grup ağacı,
    her track'te cihaz zinciri (rack içleri dahil), parametreler, sidechain (kick ducking /
    özel), muted track sınıfları, kapalı/otomasyonlu cihazlar. ~280 cihazlık set ~2 dk sürer.
    detail: "key" (varsayılan, cihaz başına önemli parametreler), "full" (inactive olmayan tüm
        parametreler, çok uzun), "chains" (sadece zincirler).
    """
    def progress(done: int, total: int, label: str) -> None:
        try:
            anyio.from_thread.run(ctx.report_progress, done, total, label)
        except Exception:
            pass  # ilerleme bildirimi opsiyonel

    try:
        report, _ = await anyio.to_thread.run_sync(lambda: take_snapshot(detail, progress))
    except (BridgeError, ValueError) as e:
        return f"HATA: {e}"
    return report


@mcp.tool()
def project_diff(set_name: str | None = None) -> str:
    """Bir set'in son iki snapshot'ını karşılaştırır, sadece değişenleri raporlar.

    Eklenen/silinen track ve cihaz, değişen parametre, mute, sidechain, mixer (vol/pan/send),
    cihaz açık/kapalı. set_name boşsa en son snapshot alınan set. Live'a bağlanmaz, diskten okur.
    """
    try:
        old, new = snapshot.latest_two(safe_set_name(set_name) if set_name else None)
        return snapshot.diff_report(old, new)
    except ValueError as e:
        return f"HATA: {e}"


def _forbid_unknown_args(server: MCPServer) -> None:
    """Tanınmayan parametreyi sessizce silmek yerine hata döndür.

    mcp kütüphanesi argümanları pydantic ile doğrular ve varsayılan olarak bilinmeyen alanları
    atar (generate_sound'a "tags" verilip kaybolması böyle oldu). Her tool'un argüman modelini
    extra="forbid" ile değiştiriyoruz. Not: _tool_manager özel bir alan; mcp güncellenince kontrol et.
    """
    for tool in server._tool_manager.list_tools():
        base = tool.fn_metadata.arg_model
        tool.fn_metadata.arg_model = type(base.__name__, (base,), {
            "__module__": base.__module__,
            "model_config": ConfigDict(**base.model_config, extra="forbid"),
        })
        tool.parameters["additionalProperties"] = False


_forbid_unknown_args(mcp)


def main() -> None:
    mcp.run()  # stdio


if __name__ == "__main__":
    main()
