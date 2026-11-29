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
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

Progress = Callable[[int, int, str], None]  # (bitti, toplam, mesaj)

DEFAULT_URL = "http://localhost:3350"
READ_TOOLS = frozenset({"ppal-read-live-set", "ppal-read-track", "ppal-read-device"})
BATCH = 20  # bir istekte okunan path sayısı
MAX_PARAMS_PAGE = 200  # Producer Pal bir okumada en fazla bu kadar parametre verir
SC_LIVE_BUDGET = 30  # hızlı okumada cache'te olmayan cihazlardan en fazla bu kadarı canlı okunur
LIVE_DEADLINE_S = 6.0  # hızlı okumada bu süre geçtiyse ek (canlı) okuma yapılmaz
LIVE_CHUNK = 5
# Sidechain girişi olan cihaz sınıfları (hızlı okumada sadece bunlarda sidechain aranır)
SIDECHAIN_CLASSES = frozenset({"Compressor", "Glue Compressor", "Gate", "Auto Filter",
                               "Multiband Dynamics", "Vocoder"})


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
                   progress: Progress | None = None, label: str = "",
                   batch: int = BATCH) -> dict[str, dict]:
        """Path'leri batch'ler halinde oku, path -> sonuç döndür."""
        out: dict[str, dict] = {}
        for i in range(0, len(paths), batch):
            if progress:
                progress(i, len(paths), label)
            chunk = paths[i:i + batch]
            res = self._call(tool, {**args, "path": ",".join(chunk)})
            items = res if isinstance(res, list) else [res]
            for item in items:
                out[item.get("path")] = item
        return out

    # --- okuma -----------------------------------------------------------------------------

    def read_raw(self, with_params: bool = True, progress: Progress | None = None) -> dict[str, Any]:
        """Set'i baştan sona oku (tam okuma). Sadece okuma çağrıları yapılır.

        Parametre okuma cihaz başına ~0.35 sn, 280 cihazlık set ~2 dk; bu yüzden hub tam okumayı
        arka planda çalıştırır. progress(yüzde, 100, aşama) çağrılır.
        """
        self.calls = 0

        def pct(v: int, label: str) -> None:
            if progress:
                progress(v, 100, label)

        pct(0, "set")
        live_set = self._call("ppal-read-live-set", {"include": ["*"]})
        track_paths = ([t["path"] for t in live_set.get("tracks", [])]
                       + [t["path"] for t in live_set.get("returnTracks", [])] + ["mt"])

        pct(3, "track'ler")
        tracks = self._read_many("ppal-read-track", track_paths, {"include": ["devices"]})

        # Kas içi cihaz ağacı (rack chain'leri, drum pad'ler, return chain'ler, Simpler sample'ı)
        pct(6, "cihaz ağacı")
        top_devices = [d["path"] for t in tracks.values() for d in t.get("devices", [])]
        trees = self._read_many("ppal-read-device", top_devices, {
            "include": ["chains", "drum-pads", "return-chains", "sample"], "maxDepth": 9})

        # Her cihazın parametreleri (sadece adreslenen cihazın kendi parametreleri gelir)
        all_paths = [p for tree in trees.values() for p in _device_paths(tree)]

        def param_progress(done: int, total: int, label: str) -> None:
            pct(10 + int(80 * done / max(total, 1)), label)

        params = (self._read_many("ppal-read-device", all_paths, {"include": ["param-values"]},
                                  param_progress, "parametreler") if with_params else {})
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

        # Audio track'lerin clip dosyaları (muted track sınıflandırması için)
        pct(90, "clip dosyaları")
        audio_paths = [t["path"] for t in live_set.get("tracks", []) if t.get("type") == "audio"
                       and not t.get("isGroup")]
        clips = self._read_many("ppal-read-track", audio_paths, {
            "include": ["arrangement-clips", "session-clips", "sample"]}) if audio_paths else {}
        pct(100, "bitti")

        return {"mode": "full", "live_set": live_set, "tracks": tracks, "device_trees": trees,
                "device_params": params, "clips": clips, "calls": self.calls}

    def read_structure(self, cache: dict[str, Any] | None = None,
                       live_budget: int = SC_LIVE_BUDGET,
                       live_deadline_s: float = LIVE_DEADLINE_S) -> dict[str, Any]:
        """Hızlı okuma (detail="chains"): parametre değerleri OKUNMAZ.

        Canlı okunanlar: set + track listesi (grup, mute, locator) ve her track'in cihaz ağacı
        (rack içleri, drum pad'ler, Simpler sample'ı, açık/kapalı). Track'ler ayrıca okunmaz:
        cihaz path'leri live set'teki deviceCount'tan kurulur (t3/d0..dN).

        Parametre gerektiren üç bilgi (Device On otomasyonu, sidechain kaynağı/kanalı, audio
        clip dosyaları) cihaz başına ~0.3 sn sürdüğü için (paramSearch filtresi de hızlandırmıyor)
        `cache`ten (son tam snapshot'ın raw'ı) alınır: track ADI + track içi cihaz path'i +
        cihaz tipi eşleşmeli. Cache'te karşılığı olmayan (yeni) cihazlar canlı okunur, en fazla
        `live_budget` tane ve sadece okuma başlayalı `live_deadline_s` geçmediyse; gerisi
        "bilinmiyor" sayılır.
        """
        started = time.monotonic()
        self.calls = 0
        live_set = self._call("ppal-read-live-set", {"include": ["tracks", "locators"]})
        all_tracks = (live_set.get("tracks", []) + live_set.get("returnTracks", [])
                      + ([live_set["mainTrack"]] if live_set.get("mainTrack") else []))
        top = [f"{t['path']}/d{j}" for t in all_tracks for j in range(t.get("deviceCount") or 0)]
        trees = self._read_many("ppal-read-device", top, {  # 60'lık batch ~2 kat hızlı (ölçüldü)
            "include": ["chains", "drum-pads", "return-chains", "sample"], "maxDepth": 9}, batch=60)
        tracks = {t["path"]: {**t, "devices": [trees.get(p, {"path": p}) for p in top
                                               if p.split("/", 1)[0] == t["path"]]}
                  for t in all_tracks}

        types = {p: d.get("type", "") for tree in trees.values() for p, d in _device_nodes(tree)}
        old = _CacheIndex(cache) if cache else None
        params: dict[str, dict] = {}
        missing: list[str] = []
        for path, typ in types.items():
            hit = old.device(live_set, path, typ) if old else None
            if hit is None:
                missing.append(path)
                continue
            plist = hit.get("parameters") or []
            params[path] = {"type": typ, "visibleParams": _visible_params(plist), "parameters": [
                p for p in plist
                if p.get("name") in ("Device On", "playbackMode")
                or p.get("name", "").startswith("sidechain")]}
        from_cache = len(params)

        # Cache'te olmayan cihazlar: süre kaldıkça canlı oku (önce sidechain'li sınıflar)
        def time_left() -> bool:
            return time.monotonic() - started < live_deadline_s

        missing.sort(key=lambda p: _split_type(types[p])[1] not in SIDECHAIN_CLASSES)
        live_read: list[str] = []
        for i in range(0, min(len(missing), live_budget), LIVE_CHUNK):
            if not time_left():
                break
            chunk = missing[i:i + LIVE_CHUNK]
            on = self._read_many("ppal-read-device", chunk,
                                 {"paramSearch": "Device On", "include": ["param-values"]})
            sc_paths = [p for p in chunk if _split_type(types[p])[1] in SIDECHAIN_CLASSES]
            sc = self._read_many("ppal-read-device", sc_paths, {
                "paramSearch": "sidechain", "include": ["param-values"]}) if sc_paths else {}
            for path in chunk:
                params[path] = {"type": types[path], "parameters": (
                    (sc.get(path) or {}).get("parameters", [])
                    + (on.get(path) or {}).get("parameters", []))}
            live_read += chunk
        skipped = missing[len(live_read):]

        clips: dict[str, dict] = {}
        new_audio = []
        for t in live_set.get("tracks", []):
            if t.get("type") != "audio" or t.get("isGroup"):
                continue
            hit = old.clips(live_set, t["path"]) if old else None
            if hit is None:
                new_audio.append(t["path"])
            else:
                clips[t["path"]] = hit
        while new_audio and time_left():
            clips.update(self._read_many("ppal-read-track", new_audio[:1], {
                "include": ["arrangement-clips", "session-clips", "sample"]}))
            new_audio = new_audio[1:]

        return {"mode": "chains", "live_set": live_set, "tracks": tracks, "device_trees": trees,
                "device_params": params, "clips": clips, "calls": self.calls,
                "cache": {"from": (cache or {}).get("_saved_at"), "devices": len(types),
                          "devices_from_cache": from_cache, "devices_live": len(live_read),
                          "devices_unknown": len(skipped), "audio_tracks_unknown": len(new_audio)}}

    def set_name(self) -> str:
        """Açık set'in adı (hızlı, ~0.2 sn): köprü ayakta mı kontrolü için de kullanılır."""
        return self._call("ppal-read-live-set", {}).get("name") or "untitled"

    def snapshot(self, with_params: bool = True, progress: Progress | None = None) -> dict[str, Any]:
        raw = self.read_raw(with_params, progress)
        return {"raw": raw, "project": normalize(raw)}

    def structure(self, cache: dict[str, Any] | None = None) -> dict[str, Any]:
        raw = self.read_structure(cache)
        return {"raw": raw, "project": normalize(raw)}


class _CacheIndex:
    """Son tam snapshot'ın raw'ında track ADI ile arama (track path'leri değişebilir)."""

    def __init__(self, raw: dict[str, Any]) -> None:
        # aynı adlı track'ler olabilir (Zug: iki "bosaltım pp"): (ad, sıra no) ile anahtarla
        self.path_by_key = {k: path for path, k in _track_keys(raw.get("live_set") or {}).items()}
        self.params = raw.get("device_params") or {}
        self.raw_clips = raw.get("clips") or {}
        self._new_keys: dict[int, dict[str, tuple]] = {}

    def _old_path(self, live_set: dict, track_path: str) -> str | None:
        keys = self._new_keys.setdefault(id(live_set), _track_keys(live_set))
        key = keys.get(track_path)
        return self.path_by_key.get(key) if key else None

    def device(self, live_set: dict, path: str, typ: str) -> dict | None:
        track_path, rest = path.split("/", 1)
        old_track = self._old_path(live_set, track_path)
        if old_track is None:
            return None
        hit = self.params.get(f"{old_track}/{rest}")
        if not hit or hit.get("type") != typ:
            return None
        return hit

    def clips(self, live_set: dict, track_path: str) -> dict | None:
        old_track = self._old_path(live_set, track_path)
        return self.raw_clips.get(old_track) if old_track else None


def _track_keys(live_set: dict) -> dict[str, tuple]:
    """track path -> (ad, aynı adlılar arasındaki sıra no)."""
    out: dict[str, tuple] = {}
    seen: dict[str, int] = {}
    for t in (live_set.get("tracks", []) + live_set.get("returnTracks", [])
              + ([live_set["mainTrack"]] if live_set.get("mainTrack") else [])):
        name = t.get("name")
        seen[name] = seen.get(name, 0) + 1
        out[t["path"]] = (name, seen[name])
    return out


# --- normalize ---------------------------------------------------------------------------------

def _device_nodes(node: dict):
    """(path, cihaz düğümü) çiftleri: kendisi + chain/pad içindekiler."""
    if node.get("path") and node.get("type") != "chain":
        yield node["path"], node
    for key in ("chains", "returnChains", "drumPads"):
        for chain in node.get(key) or []:
            for sub in chain.get("chains") or []:  # drum pad -> layer chain'leri
                for dev in sub.get("devices") or []:
                    yield from _device_nodes(dev)
            for dev in chain.get("devices") or []:
                yield from _device_nodes(dev)


def _device_paths(node: dict) -> list[str]:
    """Bir cihaz ağacındaki tüm cihaz path'leri (kendisi + chain/pad içindekiler)."""
    return [p for p, _ in _device_nodes(node)]


def _split_type(type_str: str) -> tuple[str, str]:
    """'audio-effect: Compressor' -> ('audio-effect', 'Compressor'); 'instrument-rack' -> rack."""
    if ": " in type_str:
        kind, cls = type_str.split(": ", 1)
        return kind, cls
    names = {"instrument-rack": "Instrument Rack", "drum-rack": "Drum Rack",
             "audio-effect-rack": "Audio Effect Rack", "midi-effect-rack": "MIDI Effect Rack"}
    return type_str, names.get(type_str, type_str)


def _visible_params(plist: list[dict]) -> int:
    """Live'ın dışarı açtığı parametre sayısı (Device On hariç). VST'de 0 = iç parametreler görünmüyor."""
    return sum(1 for p in plist if "id" in p and p.get("name") != "Device On")


PLAYBACK_MODES = {"classic": "Classic", "one-shot": "One-Shot", "slicing": "Slicing"}


def _param(p: dict) -> dict:
    out = {"name": p.get("name"), "value": p.get("value")}
    for k in ("unit", "state", "automation", "min", "max", "enabled"):
        if k in p:
            out[k] = p[k]
    return out


def _device(tree: dict, params: dict[str, dict], raw_mode: str = "full") -> dict:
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
    # Live'ın açtığı parametre sayısı: tam okumada sayılır, hızlı okumada cache'ten gelir
    # (None = bilinmiyor). Raporda VST'nin parametreleri görünüyor mu, buna bakılır.
    dev["visible_params"] = (full["visibleParams"] if "visibleParams" in full
                             else _visible_params(plist) if raw_mode == "full" and full else None)
    mode = next((p.get("value") for p in plist if p.get("name") == "playbackMode"), None)
    if mode:  # Simpler modu (Classic / One-Shot / Slicing); id'siz özel alan
        dev["playback_mode"] = PLAYBACK_MODES.get(mode, mode)
    for key, label in (("chains", "chains"), ("returnChains", "return_chains"),
                       ("drumPads", "drum_pads")):
        if tree.get(key):
            dev[label] = [_chain(c, params, raw_mode) for c in tree[key]]
    if full.get("macros"):
        dev["macros"] = full["macros"]
    return dev


def _chain(chain: dict, params: dict[str, dict], raw_mode: str = "full") -> dict:
    out: dict[str, Any] = {"name": chain.get("name") or "", "path": chain.get("path")}
    for k in ("state", "note", "pitch"):
        if k in chain:
            out[k] = chain[k]
    devices = list(chain.get("devices") or [])
    for sub in chain.get("chains") or []:  # drum pad katmanları
        devices += sub.get("devices") or []
    out["devices"] = [_device(d, params, raw_mode) for d in devices]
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
        devices = [_device(trees.get(d["path"], d), params, raw.get("mode", "full"))
                   for d in full.get("devices", [])]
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
        # hızlı okumada scene listesi istenmez, sayı sceneCount'tan gelir
        "scenes": len(ls["scenes"]) if ls.get("scenes") else ls.get("sceneCount", 0),
        "locators": [{"name": loc.get("name"), "time": loc.get("time")}
                     for loc in ls.get("locators") or []],
        "set_automation": ls.get("automation") or [],
        "params_read": raw.get("mode", "full") == "full" and bool(params),
        "mode": raw.get("mode", "full"),
        "cache": raw.get("cache"),
        "tracks": tracks,
        "returns": returns,
        "main": main,
    }


def safe_set_name(name: str) -> str:
    """Klasör adı için güvenli set adı."""
    s = re.sub(r"[^\w\- ]+", "", name, flags=re.UNICODE).strip().replace(" ", "-")
    return s or "untitled"
