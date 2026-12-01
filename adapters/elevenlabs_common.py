"""ElevenLabs adaptörlerinin ortak parçaları: anahtar, plan, HTTP, hata çözme."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any

from adapters.base import GenerationError

API_BASE = "https://api.elevenlabs.io"


class CopyrightError(GenerationError):
    """Music API telifli içerik (sanatçı/şarkı adı, söz) bulup reddetti; öneri varsa taşır."""

    def __init__(self, status: str, message: str, suggestion: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.suggestion = suggestion


@dataclass
class Response:
    body: bytes
    headers: dict[str, str] = field(default_factory=dict)


def api_key() -> str:
    key = os.environ.get("ELEVENLABS_API_KEY", "")
    if not key:
        raise GenerationError("ELEVENLABS_API_KEY yok. Proje klasöründeki .env dosyasına ekle.")
    return key


def plan() -> str:
    p = os.environ.get("ELEVENLABS_PLAN", "").strip().lower()
    if p not in ("free", "paid"):
        raise GenerationError("ELEVENLABS_PLAN .env'de 'free' ya da 'paid' olmalı.")
    return p


# Kredi takibi için saklanan yanıt başlıkları (hangisi gelirse).
_KEEP_HEADERS = ("song-id", "character-cost", "x-character-count", "request-id",
                 "history-item-id", "content-type")


def _parse_error(code: int, raw: bytes) -> GenerationError:
    text = raw.decode("utf-8", "replace")
    try:
        detail = json.loads(text).get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, dict):
        status = detail.get("status") or detail.get("code") or ""
        msg = detail.get("message") or text[:300]
        data = detail.get("data") or {}
        if status in ("bad_prompt", "bad_composition_plan"):
            suggestion = (data.get("prompt_suggestion") or data.get("composition_plan_suggestion")
                          if isinstance(data, dict) else None)
            return CopyrightError(status, f"ElevenLabs reddetti ({status}): {msg}", suggestion)
        return GenerationError(f"ElevenLabs HTTP {code} ({status}): {msg}")
    return GenerationError(f"ElevenLabs HTTP {code}: {text[:500]}")


def post(path: str, *, json_body: dict | None = None, files: dict[str, tuple[str, bytes, str]] | None = None,
         fields: dict[str, str] | None = None, query: str = "", timeout: float = 300.0) -> Response:
    """POST; JSON gövde ya da multipart (files: alan -> (dosya adı, veri, mime))."""
    headers = {"xi-api-key": api_key()}
    if files is not None:
        boundary = uuid.uuid4().hex
        parts: list[bytes] = []
        for k, v in (fields or {}).items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                         .encode())
        for k, (fname, data, mime) in files.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; '
                         f'filename="{fname}"\r\nContent-Type: {mime}\r\n\r\n'.encode() + data + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        data = b"".join(parts)
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    else:
        data = json.dumps(json_body or {}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    url = f"{API_BASE}{path}" + (f"?{query}" if query else "")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            kept = {h: resp.headers[h] for h in _KEEP_HEADERS if resp.headers.get(h)}
            return Response(body, kept)
    except urllib.error.HTTPError as e:
        raise _parse_error(e.code, e.read()) from None
    except urllib.error.URLError as e:
        raise GenerationError(f"ElevenLabs'a ulaşılamadı: {e.reason}") from None
    except TimeoutError:
        raise GenerationError(f"ElevenLabs {timeout:.0f} sn içinde yanıt vermedi.") from None
