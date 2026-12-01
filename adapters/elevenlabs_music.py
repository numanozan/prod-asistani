"""ElevenLabs Music (Eleven Music) adaptörü: şarkılı/enstrümantal kısa parça üretimi ve stem ayırma.

Doküman (2026-12-01 okundu):
  https://elevenlabs.io/docs/api-reference/music/compose
  https://elevenlabs.io/docs/api-reference/music/separate-stems
  https://elevenlabs.io/docs/capabilities/music , https://elevenlabs.io/music-terms
- POST /v1/music, JSON. `prompt` YA DA `composition_plan` (ikisi birden olmaz).
  `music_length_ms` 3000-600000 (sadece prompt ile; docs sayfası 3 sn-5 dk diyor),
  `force_instrumental` sadece prompt ile, `model_id` music_v1 | music_v2 | music_v2_5 (API default'u
  hâlâ music_v1; v1 31.01.2027'de kalkıyor, açıkça veriyoruz).
- v2/v2.5 composition plan = {"chunks": [{text, duration_ms 3000-120000, positive_styles,
  negative_styles}]}; text başında "[Bölüm adı]", en fazla 30 satır, satır başına 200 karakter.
- Çıktı formatı: WAV yok; mp3_48000_192 istenir, hub WAV'a çevirir.
- Telifli içerik: HTTP hata, detail.status = bad_prompt / bad_composition_plan, öneri
  detail.data.prompt_suggestion / composition_plan_suggestion.
- Music API sadece ücretli planlarda (docs: "available for paid subscribers"). Maliyet: pricing
  sayfası "about 900 [credits] per minute", plana göre değişir.
- A cappella için ayrı parametre yok; best practices: stile "a cappella" yaz. Stem ayırma ayrı
  endpoint: POST /v1/music/stem-separation (multipart `file`, ZIP döner).
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field

from adapters import elevenlabs_common as el
from adapters.base import GenerationError, GenerationResult
from hub import audio

DEFAULT_MODEL = "music_v2_5"
MODELS = ("music_v1", "music_v2", "music_v2_5")
OUTPUT_FORMAT = "mp3_48000_192"
STEMS_OUTPUT_FORMAT = "mp3_44100_128"  # 192 kbps Creator, pcm_44100 Pro istiyor
LICENSE = ("Eleven Music - ticari hak plana bağlı (music-terms Exhibit A): free = indirme yok, "
           "atıf zorunlu, API yok; Starter+ atıfsız; streaming dağıtımı Creator+; film/TV/radyo "
           "Enterprise hariç yasak")
A_CAPPELLA_POS = ["a cappella", "solo vocals", "no instruments"]
A_CAPPELLA_NEG = ["drums", "bass", "piano", "guitar", "synth", "instrumental accompaniment"]


@dataclass
class Section:
    name: str
    lyrics: str = ""
    positive_styles: list[str] = field(default_factory=list)
    negative_styles: list[str] = field(default_factory=list)
    duration_ms: int = 10000


def _dedupe(items: list[str]) -> list[str]:
    seen, out = set(), []
    for s in items:
        s = s.strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out


def _validate_lyrics(text: str, where: str) -> None:
    lines = [ln for ln in text.splitlines()]
    if len(lines) > 30:
        raise GenerationError(f"{where}: en fazla 30 satır olabilir ({len(lines)}).")
    long = [ln for ln in lines if len(ln) > 200]
    if long:
        raise GenerationError(f"{where}: satır başına en fazla 200 karakter.")


class ElevenLabsMusic:
    name = "elevenlabs_music"

    def compose(self, *, prompt: str | None, sections: list[Section] | None, length_s: float | None,
                model_id: str, force_instrumental: bool, a_cappella: bool,
                extra_styles: list[str]) -> GenerationResult:
        plan = el.plan()
        if model_id not in MODELS:
            raise GenerationError(f"model_id şunlardan biri olmalı: {', '.join(MODELS)}")
        if bool(prompt) == bool(sections):
            raise GenerationError("Ya prompt ya da sections ver (ikisi birden ya da hiçbiri olmaz).")
        if a_cappella and force_instrumental:
            raise GenerationError("a_cappella ve force_instrumental birlikte olmaz.")

        body: dict = {"model_id": model_id}
        if prompt:
            if length_s is None:
                raise GenerationError("Basit modda length (sn) zorunlu; kredi süreye göre harcanır.")
            if not 3 <= length_s <= 300:
                raise GenerationError("length 3 ile 300 sn arasında olmalı.")
            parts = [prompt.strip().rstrip(".")]
            if a_cappella:
                parts.insert(0, "A cappella")
                parts.append("solo voice only, no instruments")
            parts += extra_styles
            body["prompt"] = ", ".join(parts)
            body["music_length_ms"] = int(round(length_s * 1000))
            if force_instrumental:
                body["force_instrumental"] = True
        else:
            if model_id == "music_v1":
                raise GenerationError("sections (composition plan) v2/v2.5 şemasıyla yazıldı; "
                                      "model_id music_v2 ya da music_v2_5 olmalı.")
            if force_instrumental:
                raise GenerationError("force_instrumental sadece prompt ile çalışır; sections'ta "
                                      "lyrics'i boş bırak ve negative_styles'a 'vocals' yaz.")
            chunks = []
            for i, s in enumerate(sections):
                if not s.name or len(s.name) > 100:
                    raise GenerationError(f"sections[{i}].name 1-100 karakter olmalı.")
                if not 3000 <= s.duration_ms <= 120000:
                    raise GenerationError(f"sections[{i}].duration_ms 3000-120000 arasında olmalı.")
                _validate_lyrics(s.lyrics, f"sections[{i}].lyrics")
                pos = list(s.positive_styles) + extra_styles
                neg = list(s.negative_styles)
                if a_cappella:
                    pos = A_CAPPELLA_POS + pos
                    neg = neg + A_CAPPELLA_NEG
                text = f"[{s.name}]" + (f"\n{s.lyrics.strip()}" if s.lyrics.strip() else "")
                chunk = {"text": text, "duration_ms": int(s.duration_ms),
                         "positive_styles": _dedupe(pos)}
                if neg:
                    chunk["negative_styles"] = _dedupe(neg)
                chunks.append(chunk)
            body["composition_plan"] = {"chunks": chunks}

        resp = el.post("/v1/music", json_body=body, query=f"output_format={OUTPUT_FORMAT}")
        if not resp.body:
            raise GenerationError("Music API boş yanıt döndü.")
        wav = audio.to_wav16(resp.body)
        return GenerationResult(audio=wav, extension="wav", model=model_id, license=LICENSE,
                                params={**body, "output_format": OUTPUT_FORMAT,
                                        "response_headers": resp.headers},
                                plan=plan)

    def separate_stems(self, data: bytes, filename: str,
                       variation: str | None = None) -> tuple[dict[str, bytes], dict]:
        """Stem ayırma. Dönen: ({stem adı: WAV}, params). Kaynak sadece okunur."""
        el.plan()
        fields = {"stem_variation_id": variation} if variation else {}
        resp = el.post("/v1/music/stem-separation", files={"file": (filename, data,
                                                                    "application/octet-stream")},
                       fields=fields, query=f"output_format={STEMS_OUTPUT_FORMAT}", timeout=600)
        try:
            zf = zipfile.ZipFile(io.BytesIO(resp.body))
        except zipfile.BadZipFile:
            raise GenerationError("Stem ayırma ZIP döndürmedi.") from None
        stems = {}
        for info in zf.infolist():
            if info.is_dir():
                continue
            stem = info.filename.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            stems[stem] = audio.to_wav16(zf.read(info))
        params = {"endpoint": "/v1/music/stem-separation", "output_format": STEMS_OUTPUT_FORMAT,
                  "stem_variation_id": variation, "response_headers": resp.headers,
                  "stems": sorted(stems)}
        return stems, params
