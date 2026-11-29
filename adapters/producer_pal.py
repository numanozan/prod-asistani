"""Producer Pal köprü adaptörü: Live set'ini REST API üzerinden SADECE OKUR.

Doküman: https://producer-pal.org/guide/rest-api
  GET  /api/tools              -> tool listesi
  POST /api/tools/<tool-adı>   -> gövde = tool argümanları (JSON), cevap {"result", "isError"}

KESİN KURAL: bu adaptör Live set'inde hiçbir şeyi değiştirmez. Sadece READ_TOOLS listesindeki
tool'lar çağrılabilir; liste dışı bir tool kodda yanlışlıkla çağrılırsa istek gönderilmeden hata
fırlatılır. ppal-select bilerek listede yok: "read-only" işaretli ama Live'daki seçimi/görünümü
değiştirir.

Çıktı iki parça:
- raw: Producer Pal'dan gelen cevaplar (olduğu gibi)
- project: köprüden bağımsız, normalize edilmiş proje modeli (rapor ve diff bununla çalışır).
  Köprü değişirse sadece bu dosya değişir; model aynı kalır.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

Progress = Callable[[int, int, str], None]  # (bitti, toplam, mesaj)

DEFAULT_URL = "http://localhost:3350"
READ_TOOLS = frozenset({"ppal-read-live-set", "ppal-read-track", "ppal-read-device"})
BATCH = 20  # bir istekte okunan path sayısı
MAX_PARAMS_PAGE = 200  # Producer Pal bir okumada en fazla bu kadar parametre verir


class BridgeError(RuntimeError):
    """Köprüye ulaşılamadı ya da okuma başarısız (mesaj kullanıcıya gösterilir)."""


class ProducerPal:
    name = "producer_pal"

    def __init__(self, base_url: str | None = None, timeout: float = 60.0) -> None:
        self.base_url = (base_url or os.environ.get("PRODUCER_PAL_URL") or DEFAULT_URL).rstrip("/")
        self.timeout = timeout
        self.calls = 0

    # --- düşük seviye -----------------------------------------------------------------------

    def _call(self, tool: str, args: dict[str, Any]) -> Any:
        if tool not in READ_TOOLS:  # sadece okuma: liste dışı tool asla gönderilmez
            raise BridgeError(f"{tool} okuma tool'u değil; adaptör sadece okur.")
        req = urllib.request.Request(
            f"{self.base_url}/api/tools/{tool}?format=json&timeoutMs=50000",
            data=json.dumps(args).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise BridgeError(f"Producer Pal HTTP {e.code} ({tool}): {detail}") from None
        except urllib.error.URLError as e:
            raise BridgeError(
                f"Producer Pal'a ulaşılamadı ({self.base_url}): {e.reason}. "
                "Live açık ve Producer Pal cihazı set'te yüklü mü?") from None
        if body.get("isError"):
            raise BridgeError(f"Producer Pal hata ({tool}): {body.get('result')}")
        return body.get("result")

    def _read_many(self, tool: str, paths: list[str], args: dict[str, Any],
                   progress: Progress | None = None, label: str = "") -> dict[str, dict]:
        """Path'leri BATCH'ler halinde oku, path -> sonuç döndür."""
        out: dict[str, dict] = {}
        for i in range(0, len(paths), BATCH):
            if progress:
                progress(i, len(paths), label)
            chunk = paths[i:i + BATCH]
            res = self._call(tool, {**args, "path": ",".join(chunk)})
            items = res if isinstance(res, list) else [res]
            for item in items:
                out[item.get("path")] = item
        return out

    # --- okuma -----------------------------------------------------------------------------

    def read_raw(self, with_params: bool = True, progress: Progress | None = None) -> dict[str, Any]:
        """Set'i baştan sona oku. Sadece okuma çağrıları yapılır.

        with_params=False: parametreler okunmaz (yaklaşık 10 kat hızlı; parametre okuma cihaz
        başına ~0.35 sn, 280 cihazlık set ~2 dk).
        """
        self.calls = 0
        live_set = self._call("ppal-read-live-set", {"include": ["*"]})
        track_paths = ([t["path"] for t in live_set.get("tracks", [])]
                       + [t["path"] for t in live_set.get("returnTracks", [])] + ["mt"])

        tracks = self._read_many("ppal-read-track", track_paths, {"include": ["devices"]})

        # Kas içi cihaz ağacı (rack chain'leri, drum pad'ler, return chain'ler, Simpler sample'ı)
        top_devices = [d["path"] for t in tracks.values() for d in t.get("devices", [])]
        trees = self._read_many("ppal-read-device", top_devices, {
            "include": ["chains", "drum-pads", "return-chains", "sample"], "maxDepth": 9})

        # Her cihazın parametreleri (sadece adreslenen cihazın kendi parametreleri gelir)
        all_paths = [p for tree in trees.values() for p in _device_paths(tree)]
        params = (self._read_many("ppal-read-device", all_paths, {"include": ["param-values"]},
                                  progress, "parametreler") if with_params else {})
        for path, dev in list(params.items()):  # 200'den fazla parametre varsa sayfala
            while "paramOffset" in (dev.get("detail") or "") and dev.get("paramCount"):
                offset = len(dev["parameters"])
                if offset >= dev["paramCount"]:
                    break
                more = self._call("ppal-read-device", {
                    "path": path, "include": ["param-values"], "paramOffset": offset})
                more = more[0] if isinstance(more, list) else more
                if not more.get("parameters"):
                    break
                dev["parameters"].extend(more["parameters"])
                dev["detail"] = more.get("detail")

        # Muted track'lerin ve audio track'lerin clip dosyaları (Ctrl+D yedeği tespiti için)
        audio_paths = [t["path"] for t in live_set.get("tracks", []) if t.get("type") == "audio"
                       and not t.get("isGroup")]
        clips = self._read_many("ppal-read-track", audio_paths, {
            "include": ["arrangement-clips", "session-clips", "sample"]}) if audio_paths else {}

        return {"live_set": live_set, "tracks": tracks, "device_trees": trees,
                "device_params": params, "clips": clips, "calls": self.calls}

    def snapshot(self, with_params: bool = True, progress: Progress | None = None) -> dict[str, Any]:
        raw = self.read_raw(with_params, progress)
        return {"raw": raw, "project": normalize(raw)}


# --- normalize ---------------------------------------------------------------------------------

def _device_paths(node: dict) -> list[str]:
    """Bir cihaz ağacındaki tüm cihaz path'leri (kendisi + chain/pad içindekiler)."""
    out = [node["path"]] if node.get("path") and node.get("type") != "chain" else []
    for key in ("chains", "returnChains", "drumPads"):
        for chain in node.get(key) or []:
            for sub in chain.get("chains") or []:  # drum pad -> layer chain'leri
                for dev in sub.get("devices") or []:
                    out += _device_paths(dev)
            for dev in chain.get("devices") or []:
                out += _device_paths(dev)
    return out


def _split_type(type_str: str) -> tuple[str, str]:
    """'audio-effect: Compressor' -> ('audio-effect', 'Compressor'); 'instrument-rack' -> rack."""
    if ": " in type_str:
        kind, cls = type_str.split(": ", 1)
        return kind, cls
    names = {"instrument-rack": "Instrument Rack", "drum-rack": "Drum Rack",
             "audio-effect-rack": "Audio Effect Rack", "midi-effect-rack": "MIDI Effect Rack"}
    return type_str, names.get(type_str, type_str)


def _param(p: dict) -> dict:
    out = {"name": p.get("name"), "value": p.get("value")}
    for k in ("unit", "state", "automation", "min", "max", "enabled"):
        if k in p:
            out[k] = p[k]
    return out


def _device(tree: dict, params: dict[str, dict]) -> dict:
    kind, cls = _split_type(tree.get("type", ""))
    full = params.get(tree.get("path"), {})
    plist = full.get("parameters") or []
    dev: dict[str, Any] = {
        "path": tree.get("path"),
        "kind": kind,
        "class": cls,
        "name": tree.get("name") or cls,
        "on": not tree.get("deactivated", False),
    }
    if tree.get("sample"):
        dev["sample"] = tree["sample"]
    sc = {p["name"]: p.get("value") for p in plist if p.get("name", "").startswith("sidechain")}
    if sc.get("sidechainSourceTrackId"):
        dev["sidechain"] = {"source_id": str(sc["sidechainSourceTrackId"]),
                            "channel": sc.get("sidechainChannel")}
    dev["params"] = [_param(p) for p in plist if "id" in p]
    for key, label in (("chains", "chains"), ("returnChains", "return_chains"),
                       ("drumPads", "drum_pads")):
        if tree.get(key):
            dev[label] = [_chain(c, params) for c in tree[key]]
    if full.get("macros"):
        dev["macros"] = full["macros"]
    return dev


def _chain(chain: dict, params: dict[str, dict]) -> dict:
    out: dict[str, Any] = {"name": chain.get("name") or "", "path": chain.get("path")}
    for k in ("state", "note", "pitch"):
        if k in chain:
            out[k] = chain[k]
    devices = list(chain.get("devices") or [])
    for sub in chain.get("chains") or []:  # drum pad katmanları
        devices += sub.get("devices") or []
    out["devices"] = [_device(d, params) for d in devices]
    return out


def _sends(track: dict) -> list[dict]:
    return [{"return": s.get("return"), "db": s.get("gainDb")} for s in track.get("sends", [])]


def _clip_files(clip_track: dict | None) -> list[str]:
    if not clip_track:
        return []
    files = []
    for key in ("arrangementClips", "sessionClips"):
        for c in clip_track.get(key) or []:
            f = c.get("sampleFile") or c.get("sample")
            if f:
                files.append(f)
    return sorted(set(files))


def normalize(raw: dict[str, Any]) -> dict[str, Any]:
    ls = raw["live_set"]
    params = raw["device_params"]
    trees = raw["device_trees"]

    def track_model(t: dict, kind: str) -> dict:
        full = raw["tracks"].get(t["path"], {})
        devices = [_device(trees.get(d["path"], d), params) for d in full.get("devices", [])]
        return {
            "id": str(t.get("id")),
            "path": t["path"],
            "kind": kind,
            "type": t.get("type"),
            "name": t.get("name"),
            "is_group": bool(t.get("isGroup")),
            "group_id": str(t["groupId"]) if t.get("groupId") else None,
            "muted": t.get("state") == "muted",
            "state": t.get("state"),
            "volume_db": t.get("gainDb"),
            "pan": t.get("pan"),
            "sends": _sends(t),
            "mixer_automation": t.get("automation") or [],
            "output": (t.get("outputRoutingType") or {}).get("name"),
            "arr_clips": t.get("arrangementClipCount"),
            "session_clips": t.get("sessionClipCount"),
            "clip_files": _clip_files(raw.get("clips", {}).get(t["path"])),
            "devices": devices,
        }

    tracks = [track_model(t, "track") for t in ls.get("tracks", [])]
    returns = [track_model(t, "return") for t in ls.get("returnTracks", [])]
    main = track_model(ls["mainTrack"], "main") if ls.get("mainTrack") else None
    return {
        "name": ls.get("name") or "untitled",
        "tempo": ls.get("tempo"),
        "time_signature": ls.get("timeSignature"),
        "scale": ls.get("scale"),
        "scenes": len(ls.get("scenes") or []),
        "locators": [{"name": loc.get("name"), "time": loc.get("time")}
                     for loc in ls.get("locators") or []],
        "set_automation": ls.get("automation") or [],
        "params_read": bool(params),
        "tracks": tracks,
        "returns": returns,
        "main": main,
    }


def safe_set_name(name: str) -> str:
    """Klasör adı için güvenli set adı."""
    s = re.sub(r"[^\w\- ]+", "", name, flags=re.UNICODE).strip().replace(" ", "-")
    return s or "untitled"
