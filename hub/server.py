"""Prod Asistanı MCP hub."""

from __future__ import annotations

import os
from datetime import datetime

import anyio
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, ConfigDict, Field

from adapters import elevenlabs_common
from adapters.base import GenerationError, GenerationRequest, GenerationResult, SoundGenerator
from adapters.elevenlabs_common import CopyrightError
from adapters.elevenlabs_isolation import ElevenLabsIsolation
from adapters.elevenlabs_music import DEFAULT_MODEL as MUSIC_MODEL
from adapters.elevenlabs_music import LICENSE as MUSIC_LICENSE
from adapters.elevenlabs_music import ElevenLabsMusic, Section
from adapters.elevenlabs_sfx import ElevenLabsSFX
from adapters.producer_pal import BridgeError, ProducerPal, safe_set_name
from hub import analysis, library, mix, snapshot, snapshot_job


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

# Müzik üretimi ve vokal ayırma (değiştirilebilir adaptörler).
MUSIC = ElevenLabsMusic()
ISOLATOR = ElevenLabsIsolation()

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


class MusicSection(BaseModel):
    """generate_music composition plan bölümü."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(description="Bölüm adı, ör. 'Hook', 'Verse'")
    lyrics: str = Field("", description="Sözler, satırlar \\n ile; boş = vokalsiz bölüm")
    positive_styles: list[str] = Field(default_factory=list)
    negative_styles: list[str] = Field(default_factory=list)
    duration_ms: int = Field(10000, description="3000-120000")


def _saved_dict(saved: library.SavedSound, result: GenerationResult) -> dict:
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


def _resolve_source(file: str) -> Path:
    """Tam yol, library/ altındaki göreli yol ya da proje köküne göre yol."""
    raw = Path(file.strip().strip('"'))
    for cand in ([raw] if raw.is_absolute() else [library.LIBRARY_DIR / raw, library.ROOT / raw]):
        if cand.is_file():
            return cand.resolve()
    raise ValueError(f"Dosya bulunamadı: {file}")


@mcp.tool()
async def generate_music(
    name: str,
    prompt: str | None = None,
    sections: list[MusicSection] | None = None,
    length: float | None = None,
    bpm: int | None = None,
    key: str | None = None,
    styles: list[str] | None = None,
    force_instrumental: bool = False,
    a_cappella: bool = False,
    model_id: str = MUSIC_MODEL,
    tags: list[str] | None = None,
    tip: str = "oneshot",
) -> dict:
    """Eleven Music ile şarkılı (vokal) ya da enstrümantal kısa parça üretir, WAV olarak kaydeder.

    İki mod (birini ver):
    - prompt: basit mod, İngilizce tarif. length (sn, 3-300) zorunlu.
    - sections: composition plan. Her bölüm: name, lyrics (satırlar \\n ile, en fazla 30 satır,
      satır başına 200 karakter), positive_styles, negative_styles, duration_ms (3000-120000).
      Toplam süre bölümlerin toplamı; length kullanılmaz.
    bpm / key (ör. 125, "A minor"): stillere "125 BPM", "A minor" olarak eklenir (her bölüme).
    styles: her bölüme (ya da prompt'a) eklenecek ortak stiller.
    force_instrumental: sadece prompt modunda; vokalsiz garanti.
    a_cappella: sadece vokal iste (stile "a cappella" + enstrüman negatifleri eklenir). API'de ayrı
        bir a cappella modu YOK, garanti değil; gerekirse sonra isolate_audio(method="stems").
    model_id: music_v2_5 (varsayılan, en yeni), music_v2, music_v1 (v1 31.01.2027'de kalkıyor).
    tip: "oneshot" (varsayılan) ya da "loop"; bpm burada tip'ten bağımsız kabul edilir.
    Kayıt: vokal varsa library/vocal/, yoksa library/music/; sözler, stiller, model, plan DB'de.
    Stilde/sözde sanatçı ya da şarkı adı olursa API reddeder (bad_prompt / bad_composition_plan);
    tool önerilen alternatifi "suggestion" alanında döner, kredi harcanmaz.
    KREDİ: ~900 kredi/dakika (pricing sayfası, plana göre değişir) -> 12 sn ~180 kredi.
    Music API sadece ücretli planlarda açık. Lisans: free planda API yok; Starter+ ticari kullanım
    atıfsız, streaming dağıtımı Creator+; film/TV/radyo sadece Enterprise.
    """
    try:
        extra = ([f"{bpm} BPM"] if bpm else []) + ([key.strip()] if key else []) + list(styles or [])
        has_lyrics = any(s.lyrics.strip() for s in sections or [])
        vocal = a_cappella or (not force_instrumental and (bool(prompt) or has_lyrics))
        category = "vocal" if vocal else "music"
        extra_tags = ([key] if key else []) + (["sung"] if vocal else []) + (
            ["acappella"] if a_cappella else [])
        check = library.check_tags(category, tip, tags, bpm, bpm_any_tip=True, extra_tags=extra_tags)
        library.short_name(name)
        secs = [Section(s.name, s.lyrics, s.positive_styles, s.negative_styles, s.duration_ms)
                for s in sections or []]
        result = await anyio.to_thread.run_sync(lambda: MUSIC.compose(
            prompt=prompt, sections=secs or None, length_s=length, model_id=model_id,
            force_instrumental=force_instrumental, a_cappella=a_cappella, extra_styles=extra))
        lyrics = "\n\n".join(f"[{s.name}]\n{s.lyrics.strip()}" for s in secs if s.lyrics.strip()) or None
        if prompt:
            stored_prompt = result.params["prompt"]
        else:
            stored_prompt = " | ".join(
                f"[{s.name}] " + ", ".join(c["positive_styles"])
                + (f" (neg: {', '.join(c['negative_styles'])})" if c.get("negative_styles") else "")
                for s, c in zip(secs, result.params["composition_plan"]["chunks"]))
        total_ms = int(length * 1000) if prompt else sum(s.duration_ms for s in secs)
        result.params["requested_length_s"] = total_ms / 1000
        result.params["estimated_credits"] = round(total_ms / 60000 * 900)
        saved = await anyio.to_thread.run_sync(lambda: library.save(
            result, prompt=stored_prompt, adapter=MUSIC.name, name=name, check=check,
            analyzer=ANALYZER, lyrics=lyrics))
    except CopyrightError as e:
        return {"ok": False, "error": str(e), "status": e.status, "suggestion": e.suggestion,
                "note": "Telifli içerik (sanatçı/şarkı adı ya da söz) bulundu, üretim yapılmadı. "
                        "suggestion'daki alternatifle tekrar dene."}
    except (GenerationError, ValueError) as e:
        return {"ok": False, "error": str(e)}
    out = _saved_dict(saved, result)
    out["lyrics"] = lyrics
    out["estimated_credits"] = result.params["estimated_credits"]
    out["response_headers"] = result.params.get("response_headers")
    return out


@mcp.tool()
async def isolate_audio(
    file: str,
    name: str,
    tags: list[str] | None = None,
    start: str | float | None = None,
    end: str | float | None = None,
    method: str = "isolator",
    stem_variation: str | None = None,
    keep_all_stems: bool = False,
) -> dict:
    """Bir ses dosyasından vokali ayırır, library/vocal/ altına WAV olarak kaydeder.

    file: tam yol (ör. analiz\\referans\\...\\x.mp3) ya da library/ içindeki göreli yol
        (ör. "vocal/vocal_cabaret-hook_0001.wav"). KAYNAK DOSYA HİÇ DEĞİŞTİRİLMEZ, SİLİNMEZ.
    start / end: sadece bu aralık gönderilir (saniye ya da "dakika:saniye"); kredi süreye göre.
    method:
      "isolator" (varsayılan): ElevenLabs Voice Isolator (/v1/audio-isolation). Gürültü, cızırtı,
          oda sesi temizler; konuşma için yapılmış, müzikten vokal ayırmaya özel optimize değil.
          1000 kredi/dakika. Sınır: 500 MB, 1 saat. Girdi: WAV, MP3, FLAC, OGG, AIFF, M4A, AAC, OPUS.
      "stems": Eleven Music stem ayırma (/v1/music/stem-separation); şarkıdan vokal için.
          Ücretli plan ister, maliyeti dokümanda yok. stem_variation: API'nin stem_variation_id'si
          (boş = API varsayılanı). keep_all_stems=True ise diğer stem'ler de library/music/'e kaydedilir.
    DB'ye kaynak dosya yolu, aralık, model, plan ve "isolated" tag'i yazılır.
    """
    if method not in ("isolator", "stems"):
        return {"ok": False, "error": "method 'isolator' ya da 'stems' olmalı."}
    try:
        src = _resolve_source(file)
        a, b = mix.parse_time(start, "start"), mix.parse_time(end, "end")
        library.short_name(name)
        check = library.check_tags("vocal", "oneshot", tags, None,
                                   extra_tags=["isolated"] + (["stem"] if method == "stems" else []))
        rng = f" [{a or 0:.2f}-{'son' if b is None else f'{b:.2f}'} sn]" if (a or b) else ""
        if method == "isolator":
            result = await anyio.to_thread.run_sync(lambda: ISOLATOR.isolate(src, a, b))
            saved = await anyio.to_thread.run_sync(lambda: library.save(
                result, prompt=f"isolate (voice isolator): {src.name}{rng}", adapter=ISOLATOR.name,
                name=name, check=check, analyzer=ANALYZER, source_file=str(src)))
            out = _saved_dict(saved, result)
            out["source_file"] = str(src)
            out["estimated_credits"] = result.params["estimated_credits"]
            out["response_headers"] = result.params.get("response_headers")
            return out

        data, fname, dur = await anyio.to_thread.run_sync(lambda: ISOLATOR.prepare(src, a, b))
        stems, params = await anyio.to_thread.run_sync(
            lambda: MUSIC.separate_stems(data, fname, stem_variation))
        vocal_keys = [k for k in stems if "vocal" in k.lower() or "voice" in k.lower()]
        if not vocal_keys:
            return {"ok": False, "error": f"ZIP'te vokal stem'i bulunamadı: {sorted(stems)}"}
        plan = elevenlabs_common.plan()
        results = []
        for k in sorted(stems, key=lambda k: k not in vocal_keys):
            if k not in vocal_keys and not keep_all_stems:
                continue
            res = GenerationResult(audio=stems[k], extension="wav", model="music_stem_separation",
                                   license=MUSIC_LICENSE, plan=plan,
                                   params={**params, "stem": k, "source_file": str(src),
                                           "start_s": a, "end_s": b, "sent_duration_s": round(dur, 3)})
            chk = check if k in vocal_keys else library.check_tags(
                "music", "oneshot", tags, None, extra_tags=["stem", k])
            saved = await anyio.to_thread.run_sync(lambda: library.save(
                res, prompt=f"stem '{k}': {src.name}{rng}", adapter=MUSIC.name, name=name,
                check=chk, analyzer=ANALYZER, source_file=str(src)))
            d = _saved_dict(saved, res)
            d["stem"] = k
            results.append(d)
        return {"ok": True, "source_file": str(src), "stems_in_zip": sorted(stems), "saved": results}
    except CopyrightError as e:
        return {"ok": False, "error": str(e), "status": e.status, "suggestion": e.suggestion}
    except (GenerationError, ValueError) as e:
        return {"ok": False, "error": str(e)}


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


def quick_snapshot() -> str:
    """detail="chains": parametresiz hızlı okuma (senkron, hedef <10 sn), rapor döner.
    Device On otomasyonu / sidechain / audio dosyaları o set'in son tam snapshot'ından alınır.
    Diske snapshot olarak YAZILMAZ (diff ve project_report sadece tam snapshot'larla çalışır)."""
    name = BRIDGE.set_name()
    last = snapshot.latest_completed(safe_set_name(name))
    cache = None
    if last is not None:
        cache = snapshot.load(last)["raw"]
        cache["_saved_at"] = snapshot.age_text(last)
    snap = BRIDGE.structure(cache)
    notes = []
    if snapshot_job.is_running():
        notes.append("Arka planda tam okuma sürüyor: " + snapshot_job.running_text(
            snapshot_job.read_status()) + ".")
    return snapshot.compact_report(snap["project"], detail="chains", calls=snap["raw"].get("calls"),
                                   notes=notes)


@mcp.tool()
async def project_snapshot(detail: str = "key") -> str:
    """Açık Live set'i Producer Pal REST'ten okur (SADECE OKUMA).

    detail="chains": hızlı okuma (~5-10 sn), raporu HEMEN döner: grup ağacı, track'ler, cihaz
        zincirleri (rack içleri dahil), Simpler sample'ı, mute, cihaz açık/kapalı. Parametre
        okumaz; Device On otomasyonu ve sidechain son tam snapshot'tan gelir.
    detail="key" / "full": tam okumayı (parametreler dahil, ~2 dk) ARKA PLANDA başlatır ve hemen
        döner ("başladı" / "zaten çalışıyor, %X" / hata). İlerleme: project_snapshot_status().
        Bitince rapor: project_report(detail="key" ya da "full"). Aynı anda tek okuma çalışır.
    """
    if detail not in snapshot.DETAILS:
        return f"HATA: detail şunlardan biri olmalı: {', '.join(snapshot.DETAILS)}"
    try:
        if detail == "chains":
            return await anyio.to_thread.run_sync(quick_snapshot)
        return snapshot_job.start(ProducerPal())
    except (BridgeError, ValueError) as e:
        return f"HATA: {e}"


@mcp.tool()
def project_snapshot_status() -> str:
    """Arka plandaki tam okuma çalışıyor mu, yüzde kaç; son tamamlanan snapshot'ın zamanı ve
    set adı; son hata. Live'a bağlanmaz."""
    return snapshot_job.status_text()


@mcp.tool()
def project_report(detail: str = "key", track: str | None = None) -> str:
    """En son TAMAMLANMIŞ snapshot'ın raporu, diskten, anında (Live'a bağlanmaz).

    detail: "key" (varsayılan; cihaz başına önemli parametreler, nötr değerler atılmış),
        "full" (inactive olmayan tüm parametreler, filtresiz, çok uzun), "chains" (sadece zincirler).
    track: sadece o track (ör. "KICK GRP"); grupsa alt track'leriyle birlikte.
    Arka planda yeni okuma sürüyorsa bunu ve hangi snapshot'ın kullanıldığını yazar.
    """
    if detail not in snapshot.DETAILS:
        return f"HATA: detail şunlardan biri olmalı: {', '.join(snapshot.DETAILS)}"
    last = snapshot.latest_completed()
    if last is None:
        return "HATA: henüz tamamlanmış snapshot yok. Önce project_snapshot() çalıştır."
    st = snapshot_job.read_status()
    notes = [f"Snapshot: {snapshot.age_text(last)}."]
    if snapshot_job.is_running(st):
        notes.append(f"DİKKAT: arka planda yeni okuma sürüyor ({snapshot_job.running_text(st)}); "
                     f"bu rapor önceki snapshot'tan ({snapshot.snapshot_time(last):%H:%M:%S}).")
    try:
        data = snapshot.load(last)
        return snapshot.compact_report(data["project"], saved_path=last, detail=detail,
                                       track=track, notes=notes,
                                       calls=data.get("raw", {}).get("calls"))
    except ValueError as e:
        return f"HATA: {e}"


@mcp.tool()
def project_diff(set_name: str | None = None) -> str:
    """Bir set'in son iki tamamlanmış snapshot'ını karşılaştırır, sadece değişenleri raporlar.

    Eklenen/silinen track ve cihaz, değişen parametre, mute, sidechain, mixer (vol/pan/send),
    cihaz açık/kapalı, otomasyon eklenmesi/kaldırılması. İki snapshot'ta da otomasyonlu olan
    parametrelerin değer farkı (playhead'e bağlı) listelenmez, sonda tek satırda sayılır.
    set_name boşsa en son snapshot alınan set. Live'a bağlanmaz, diskten okur.
    """
    try:
        old, new = snapshot.latest_two(safe_set_name(set_name) if set_name else None)
        return snapshot.diff_report(old, new)
    except ValueError as e:
        return f"HATA: {e}"


@mcp.tool()
async def analyze_mix(
    file: str | None = None,
    references: list[str] | None = None,
    start: str | float | None = None,
    end: str | float | None = None,
    song: str | None = None,
) -> str:
    """Mix export'unu ölçer, referanslarla karşılaştırır (Track Tool WAV sekmesinin hub hali).

    file: ses dosyası (tam yol ya da analiz/export içindeki ad). Boşsa analiz/export'taki en yeni.
    references: referans dosyaları (tam yol ya da referans klasöründeki ad). Boşsa
        analiz/referans/<song>/ içindeki hepsi. Klasör yok/boşsa referanssız analiz.
    song: referans klasörü adı. Boşsa açık Live set'inin adı (Producer Pal, sadece okuma), o da
        yoksa son snapshot'ın set adı.
    start / end: sadece bu aralık (saniye ya da "dakika:saniye", ör. "2:15"). Sadece mix'e
        uygulanır, referanslar tüm parça.
    Ölçümler: integrated / max short-term / max momentary LUFS (BS.1770), LRA, true peak (4x),
    sample peak, PLR, BPM, crest, korelasyon, S/M genişlik (tüm ve <120 Hz), 7 bant dengesi.
    Referanslar mix'in integrated LUFS'una eşitlenip bant farkları öyle hesaplanır; loudness ham.
    Formatlar: WAV, AIFF, FLAC, MP3. Tam sonuç analiz/sonuclar/ altına JSON yazılır.
    """
    try:
        report, _ = await anyio.to_thread.run_sync(
            lambda: mix.run(file=file, references=references, start=start, end=end, song=song,
                            bridge_name=ProducerPal(timeout=5.0).set_name))
        return report
    except ValueError as e:
        return f"HATA: {e}"
    except Exception as e:  # beklenmeyen: sohbete kısa hata
        return f"HATA (beklenmeyen): {type(e).__name__}: {e}"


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
