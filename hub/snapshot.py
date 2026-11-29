"""Live set snapshot'ı: diske tam JSON, sohbete kompakt metin rapor, iki snapshot arası diff.

Köprüden bağımsızdır: adaptörün verdiği normalize proje modeliyle çalışır
(bkz. adapters/producer_pal.py -> normalize). Kurallar rules/snapshot.json'da.

Dosyalar: snapshots/<set_adı>/<YYYYMMDD-HHMMSS>.json  (repo dışı veri, .gitignore'da)
"""

from __future__ import annotations

import difflib
import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from hub.library import ROOT

SNAPSHOT_DIR = ROOT / "snapshots"
RULES_PATH = ROOT / "rules" / "snapshot.json"
SEND_OFF_DB = -70  # Live'da send'in en alt değeri (-inf) Producer Pal'da -70 görünüyor
SNAP_RE = re.compile(r"^\d{8}-\d{6}\.json$")  # tamamlanmış snapshot dosyası (.tmp'ler hariç)

LEGEND = ("İşaretler: * = otomasyonlu (anlık değer yanıltıcı olabilir), "
          "[kapalı] = cihaz kapalı, otomasyonu yok; [oto-açılır] = şu an kapalı, Device On "
          "otomasyonlu; [oto-kapanır] = şu an açık, Device On otomasyonlu. "
          "Default değer verisi yok (Producer Pal açmıyor): inactive parametreler atıldı, "
          "default'a eşit olanlar ATILAMADI. Nötr değerler (Output/Out/Gain 0dB, Pan merkez, "
          "zaman tabanlı olmayan cihazda Dry/Wet 100%) ve etkisiz Simpler ayarları (S Start/Length tam "
          "sample, Tr/Detune 0, Pe < Env 0, açık Lowpass filtre, Trigger) yazılmadı. Tam liste JSON'da.")
LEGEND_FULL = LEGEND.split(" Nötr değerler")[0] + " Tam liste JSON'da."
LEGEND_CHAINS = ("İşaretler: [kapalı] = cihaz kapalı, otomasyonu yok; [oto-açılır] = şu an kapalı, "
                 "Device On otomasyonlu; [oto-kapanır] = şu an açık, Device On otomasyonlu. "
                 "Parametre yok (hızlı okuma).")


def load_rules() -> dict:
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


# --- kaydetme / yükleme ------------------------------------------------------------------------

def save(snapshot: dict, set_folder: str) -> Path:
    """Önce geçici dosyaya yaz, bitince taşı: yarım dosya asla snapshot sayılmaz."""
    folder = SNAPSHOT_DIR / set_folder
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def snapshot_files(set_folder: str) -> list[Path]:
    """Bir set'in tamamlanmış snapshot'ları, eskiden yeniye (sadece <YYYYMMDD-HHMMSS>.json)."""
    folder = SNAPSHOT_DIR / set_folder
    if not folder.is_dir():
        return []
    return sorted(f for f in folder.iterdir() if SNAP_RE.match(f.name))


def latest_completed(set_folder: str | None = None) -> Path | None:
    """En son tamamlanmış snapshot (set verilmezse tüm set'ler arasında)."""
    if not SNAPSHOT_DIR.exists():
        return None
    folders = ([SNAPSHOT_DIR / set_folder] if set_folder
               else [f for f in SNAPSHOT_DIR.iterdir() if f.is_dir()])
    files = [f for folder in folders for f in snapshot_files(folder.name)]
    return max(files, key=lambda f: f.stem) if files else None


def snapshot_time(path: Path) -> datetime:
    return datetime.strptime(path.stem, "%Y%m%d-%H%M%S")


def age_text(path: Path) -> str:
    """'zug, 29.11 15:32:02 (12 dk önce)'."""
    t = snapshot_time(path)
    mins = int((datetime.now() - t).total_seconds() // 60)
    ago = "az önce" if mins < 1 else (f"{mins} dk önce" if mins < 120 else f"{mins // 60} saat önce")
    return f"{path.parent.name}, {t:%d.%m %H:%M:%S} ({ago})"


def latest_two(set_folder: str | None = None) -> tuple[Path, Path]:
    if set_folder is None:
        last = latest_completed()
        if last is None:
            raise ValueError("Henüz snapshot yok. Önce project_snapshot çalıştır.")
        set_folder = last.parent.name
    files = snapshot_files(set_folder)
    if len(files) < 2:
        raise ValueError(f"'{set_folder}' için en az iki snapshot gerekli (var: {len(files)}).")
    return files[-2], files[-1]


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# --- yardımcılar -------------------------------------------------------------------------------

def _all_tracks(p: dict) -> list[dict]:
    return p["tracks"] + p["returns"] + ([p["main"]] if p.get("main") else [])


def _walk(devices: list[dict], parents: tuple[str, ...] = ()):
    """(device, parent_names) çiftleri; rack chain'leri ve pad'ler dahil."""
    for d in devices:
        yield d, parents
        for key in ("chains", "return_chains", "drum_pads"):
            for ch in d.get(key) or []:
                yield from _walk(ch["devices"], parents + (d["name"],))


def _walk_no_pads(devices: list[dict], parents: tuple[str, ...] = ()):
    """_walk gibi ama drum pad'lerin içine girmez (16 slice'ın parametreleri raporu şişirir)."""
    for d in devices:
        yield d, parents
        for key in ("chains", "return_chains"):
            chains = d.get(key) or []
            for ch in chains:
                # tek chain'li rack'te rack adı (Clipper), çok chain'lide chain adı (Tom Blue Room 1)
                label = d["name"] if len(chains) == 1 else (ch["name"] or d["name"])
                yield from _walk_no_pads(ch["devices"], parents + (label,))


def _device_on_auto(d: dict) -> str | None:
    for p in d["params"]:
        if p["name"] == "Device On":
            return p.get("automation")
    return None


def device_status(d: dict) -> str | None:
    auto = _device_on_auto(d)
    if not d["on"]:
        return "oto-açılır" if auto else "kapalı"
    return "oto-kapanır" if auto else None


def _is_plugin(d: dict, rules: dict) -> bool:
    """VST/AU mu? Producer Pal okumada format/vendor vermiyor (sadece create-device veriyor),
    tip alanı Live'ın sınıf adı: native listede olmayan = plug-in."""
    return d["class"] not in set(rules["native_devices"])


def _plugin_params_visible(d: dict) -> bool | None:
    """VST'nin Live'a açtığı parametre var mı (Device On hariç). None = bilinmiyor."""
    return None if d.get("visible_params") is None else d["visible_params"] > 0


def _fmt_num(v: float) -> str:
    if isinstance(v, bool):
        return str(v)
    if v == 0:
        return "0"
    a = abs(v)
    if a >= 100:
        s = f"{v:.0f}"
    elif a >= 10:
        s = f"{v:.1f}"
    elif a >= 1:
        s = f"{v:.2f}"
    else:
        s = f"{v:.3f}"
    s = s.rstrip("0").rstrip(".") if "." in s else s
    return s


def fmt_value(p: dict) -> str:
    v, unit = p.get("value"), p.get("unit")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return str(v)
    if unit == "Hz" and abs(v) >= 1000:
        return f"{_fmt_num(v / 1000)}kHz"
    if unit == "pan":
        if abs(v) < 0.005:
            return "C"
        return f"{round(abs(v) * 50)}{'L' if v < 0 else 'R'}"
    unit = {"degrees": "°", "semitones": "st", "cents": "ct"}.get(unit, unit)
    return f"{_fmt_num(v)}{unit or ''}"


def fmt_param(p: dict, rules: dict) -> str | None:
    """'Threshold -20 dB' -> 'Thr -20dB'. None = rapora girmez."""
    name = p["name"]
    if p.get("state") == "inactive" or name in rules["drop_params"]:
        return None
    short = rules["param_short"].get(name, name)
    v = p.get("value")
    star = "*" if p.get("automation") else ""
    if v in ("On", "Off") and "options" not in p:  # aç/kapa düğmesi
        if v == "Off":
            return f"{short or name} off{star}" if star else None
        return f"{short or name}{star}"
    val = fmt_value(p)
    return f"{short} {val}{star}" if short else f"{val}{star}"


def _match(p: dict | None, cond: Any) -> bool:
    """effectless koşulu: sabit değer = tam eşit; {"min": x} / {"max": x} = aralık."""
    if p is None:
        return False
    v = p.get("value")
    if isinstance(cond, dict):
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            return False
        return v >= cond.get("min", -math.inf) and v <= cond.get("max", math.inf)
    return v == cond


def effectless_names(d: dict, rules: dict) -> set[str]:
    """rules/snapshot.json effectless: bu cihazda sese etkisi olmayan parametre adları.

    Kural "default'a eşit mi" değil "etkisi var mı": bir grubun bütün koşulları tutarsa grubun
    parametreleri yazılmaz; biri tutmazsa hepsi yazılır. Gruptaki (ya da koşuldaki) bir parametre
    otomasyonluysa grup atılmaz. Sadece key raporu; JSON ve full aynı kalır.
    """
    groups = (rules.get("effectless") or {}).get(d["class"]) or []
    if not groups:
        return set()
    pv = {p["name"]: p for p in d["params"]}
    out: set[str] = set()
    for g in groups:
        names = set(g["params"]) | set(g["when"])
        if any((pv.get(n) or {}).get("automation") for n in names):
            continue
        if all(_match(pv.get(n), c) for n, c in g["when"].items()):
            out |= set(g["params"])
    return out


def is_neutral(p: dict, device_class: str, rules: dict) -> bool:
    """rules/snapshot.json neutral_values: rapordan atılacak nötr değer mi?

    Parametre adı TAM eşleşmeli (substring değil: "S/C Gain" "Gain" kuralına girmez).
    Otomasyonlu parametre asla nötr sayılmaz. Sadece sohbet raporunu kısaltır; JSON'a dokunmaz.
    """
    if p.get("automation"):
        return False
    nv = rules.get("neutral_values") or {}
    name, v, unit = p.get("name"), p.get("value"), p.get("unit")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    if name in nv.get("zero_db", []) and unit == "dB" and v == 0:
        return True
    if name in nv.get("center_pan", []) and unit == "pan" and v == 0:
        return True
    if (name in nv.get("full_wet", []) and unit == "%" and v == 100
            and device_class not in nv.get("keep_wet_devices", [])):
        return True
    return False


def _short_dev(d: dict, rules: dict) -> str:
    return rules["device_short"].get(d["class"], d["class"])


def _sample_name(path: str | None) -> str | None:
    if not path:
        return None
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def _chain_sig(devs: list[dict]) -> tuple:
    return tuple((d["class"], _sample_name(d.get("sample"))) for d in devs)


def chain_text(devices: list[dict], rules: dict) -> str:
    """Cihaz zinciri tek satırda: Simpler(kick.wav) → EQ Eight → Clipper[Saturator]."""
    return " → ".join(_device_label(d, rules) for d in devices) or "(cihaz yok)"


def _device_label(d: dict, rules: dict) -> str:
    cls, name = d["class"], d["name"]
    mode = f"[{d['playback_mode']}]" if d.get("playback_mode") else ""
    if d.get("sample"):
        base = f"{cls}{mode}({_sample_name(d['sample'])})"
    elif _is_plugin(d, rules):
        # Live parametre açıyorsa (Free Clip 2 gibi) değerler raporda yazılır, sadece VST işareti
        base = (f"{cls} (VST, parametreler görünmüyor)" if _plugin_params_visible(d) is False
                else f"{cls} (VST)")
    elif cls.startswith("Max "):
        base = f"{name} (M4L)"
    elif "rack" in d["kind"]:
        base = name
    elif name != cls:
        base = f"{cls}({name})"
    else:
        base = cls
    st = device_status(d)
    if st:
        base += f"[{st}]"
    if d.get("drum_pads"):
        base += "{" + _pads_text(d["drum_pads"], rules) + "}"
    elif d.get("chains"):
        inner = []
        for ch in d["chains"]:
            txt = chain_text(ch["devices"], rules)
            label = ch["name"]
            # tek chain ve adı içindeki tek cihazla aynıysa adı tekrar etme
            if len(d["chains"]) == 1 and len(ch["devices"]) == 1 and label in (
                    ch["devices"][0]["name"], ch["devices"][0]["class"]):
                inner.append(txt)
            else:
                inner.append(f"{label}: {txt}")
        base += "{" + " | ".join(inner) + "}"
    return base


def _pads_text(pads: list[dict], rules: dict) -> str:
    groups: dict[tuple, list[dict]] = {}
    for pad in pads:
        groups.setdefault(_chain_sig(pad["devices"]), []).append(pad)
    parts = []
    for sig, members in groups.items():
        txt = chain_text(members[0]["devices"], rules)
        if len(members) == 1:
            parts.append(f"{members[0].get('pitch') or members[0]['name']}: {txt}")
        else:
            parts.append(f"{len(members)} pad: {txt}")
    return " | ".join(parts)


def _eq8_text(d: dict) -> list[str]:
    """EQ Eight: açık bantlar 'HP12 102Hz Q0.63', 'Bell 383Hz +0.9dB Q0.71'."""
    pv = {p["name"]: p for p in d["params"] if p.get("state") != "inactive"}
    bands = []
    for n in range(1, 9):
        on = pv.get(f"{n} Filter On A")
        if not on or on.get("value") != "On":
            continue
        typ = str((pv.get(f"{n} Filter Type A") or {}).get("value", "?"))
        typ = (typ.replace("High Pass ", "HP").replace("Low Pass ", "LP").replace("dB", "")
               .replace("Low Shelf", "LoShelf").replace("High Shelf", "HiShelf"))
        txt = f"{n}:{typ}"
        for key, pre in (("Frequency", ""), ("Gain", ""), ("Q", "Q")):
            p = pv.get(f"{n} {key} A")
            if p is not None:
                txt += f" {pre}{fmt_value(p)}{'*' if p.get('automation') else ''}"
        bands.append(txt)
    out = []
    for name in ("Output", "Scale"):
        p = pv.get(name)
        if p and (p.get("automation") or p.get("value") not in (0, 100)):
            out.append(fmt_param(p, load_rules()) or "")
    return [", ".join(bands) or "bant yok"] + [x for x in out if x]


def _param_lines(track: dict, rules: dict, detail: str = "key") -> list[str]:
    """Her cihaz için 'Comp: Thr -20dB, Ratio 6, ...' satırı."""
    meters = set(rules["meter_devices"])
    lines = []
    seen: dict[str, int] = {}
    for d, parents in _walk_no_pads(track["devices"]):
        if d["class"] in meters or (_is_plugin(d, rules) and not _plugin_params_visible(d)):
            # parametresi görünmeyen VST: sadece otomasyonlu parametre adları
            autos = [p["name"] for p in d["params"] if p.get("automation") and p["name"] != "Device On"]
            if autos and _is_plugin(d, rules):
                lines.append(f"{d['class']}: otomasyon {', '.join(autos)}")
            continue
        key = rules["key_params"].get(d["class"]) if detail == "key" else None
        # nötr değer filtresi: sadece key; full her şeyi yazar
        if detail == "key":
            gone = effectless_names(d, rules)
            plist = [p for p in d["params"]
                     if not is_neutral(p, d["class"], rules) and p["name"] not in gone]
        else:
            plist = d["params"]
        if detail == "key" and d["class"] == "EQ Eight":
            parts = _eq8_text(d)
        elif detail == "key" and "rack" in d["kind"]:
            # rack: sadece map'li macro'lar ve otomasyonlu olanlar
            mapped = set((d.get("macros") or {}).get("mapped") or [])
            parts = [s for p in plist
                     if (p.get("automation") or (p["name"].startswith("Macro ")
                         and p["name"].split()[-1].isdigit() and int(p["name"].split()[-1]) in mapped))
                     and (s := fmt_param(p, rules))]
        else:
            parts = [s for p in plist
                     if (key is None or p["name"] in key or p.get("automation"))
                     and (s := fmt_param(p, rules))]
        if not d.get("sidechain"):  # sidechain yoksa S/C ayarları anlamsız
            parts = [s for s in parts if not s.startswith("S/C")]
        if not parts:
            continue
        label = _short_dev(d, rules)
        seen[label] = seen.get(label, 0) + 1
        if seen[label] > 1:
            label = f"{label}#{seen[label]}"
        if parents:
            label = ">".join(parents[-1:]) + ">" + label
        st = device_status(d)
        if st:
            label += f"[{st}]"
        lines.append(f"{label}: {', '.join(parts)}")
    return lines


def _mixer_text(t: dict) -> str:
    parts = []
    auto = set(t.get("mixer_automation") or [])
    if t.get("volume_db") not in (None, 0):
        parts.append(f"vol {_fmt_num(t['volume_db'])}dB{'*' if 'gainDb' in auto else ''}")
    elif "gainDb" in auto:
        parts.append("vol 0dB*")
    if t.get("pan") not in (None, 0):
        parts.append(f"pan {fmt_value({'value': t['pan'], 'unit': 'pan'})}{'*' if 'pan' in auto else ''}")
    for s in t.get("sends") or []:
        if s.get("db") is not None and s["db"] > SEND_OFF_DB:
            parts.append(f"send {s['return']} {_fmt_num(s['db'])}dB")
    others = auto - {"gainDb", "pan"}
    if others:
        parts.append("oto: " + ",".join(sorted(others)))
    return ", ".join(parts)


def _clip_text(t: dict) -> str:
    parts = []
    if t.get("arr_clips"):
        parts.append(f"arr:{t['arr_clips']}")
    if t.get("session_clips"):
        parts.append(f"ses:{t['session_clips']}")
    return " ".join(parts)


# --- sidechain ve muted analizi ----------------------------------------------------------------

def sidechains(p: dict) -> list[dict]:
    """Tüm sidechain bağlantıları, kaynak ID'si track adına çevrilmiş."""
    by_id = {t["id"]: t for t in _all_tracks(p)}
    out = []
    for t in _all_tracks(p):
        comps: dict[str, int] = {}
        for d, parents in _walk(t["devices"]):
            if not d.get("sidechain"):
                continue
            comps[d["class"]] = comps.get(d["class"], 0) + 1
            sc_on = next((x["value"] for x in d["params"] if x["name"] == "S/C On"), None)
            src = by_id.get(d["sidechain"]["source_id"])
            out.append({
                "track": t["name"], "track_id": t["id"], "device": d["class"],
                "device_path": d["path"], "index": comps[d["class"]], "in_rack": bool(parents),
                "source": src["name"] if src else f"id {d['sidechain']['source_id']}",
                "source_id": d["sidechain"]["source_id"], "channel": d["sidechain"]["channel"],
                "sc_on": sc_on, "status": device_status(d),
            })
    return out


def _sc_label(s: dict, count_by_track: dict[tuple, int]) -> str:
    label = s["track"]
    extra = []
    if count_by_track[(s["track"], s["device"])] > 1:
        extra.append(f"{s['index']}. {_short(s['device'])}")
    if s["in_rack"]:
        extra.append("rack içinde")
    if s["status"]:
        extra.append(s["status"])
    if s["sc_on"] == "Off":
        extra.append("S/C kapalı")
    return f"{label} ({', '.join(extra)})" if extra else label


def _short(cls: str) -> str:
    return {"Compressor": "comp", "Glue Compressor": "glue", "Gate": "gate"}.get(cls, cls)


def sidechain_section(p: dict, rules: dict, only: set[str] | None = None) -> list[str]:
    """only: track adları verilirse sadece bunlara gelen ya da bunlardan çıkan sidechain'ler."""
    scs = [s for s in sidechains(p)
           if only is None or s["track"] in only or s["source"] in only]
    if not scs:
        return ["Sidechain yok."]
    count: dict[tuple, int] = {}
    for s in scs:
        count[(s["track"], s["device"])] = count.get((s["track"], s["device"]), 0) + 1
    kick_names = {n.lower() for n in rules["kick_ducking_sources"]}
    lines = []
    kick = [s for s in scs if s["source"].lower() in kick_names]
    if kick:
        src = kick[0]["source"]
        post_fx = [s for s in kick if s["channel"] == "Post FX"]
        other = [s for s in kick if s["channel"] != "Post FX"]
        lines.append(f"Kick ducking ({src} → Post FX, {len(post_fx)}): "
                     + ", ".join(_sc_label(s, count) for s in post_fx))
        if other:
            lines.append(f"  DİKKAT {src} Post FX dışı: "
                         + ", ".join(f"{_sc_label(s, count)} [{s['channel']}]" for s in other))
    rest = [s for s in scs if s["source"].lower() not in kick_names]
    if rest:
        lines.append("Özel sidechain:")
        by_src: dict[str, list[dict]] = {}
        for s in rest:
            by_src.setdefault(s["source"], []).append(s)
        for src, items in by_src.items():
            lines.append(f"  {src} → " + ", ".join(
                f"{_sc_label(s, count)} [{s['channel']}]" for s in items))
    return lines


SAME_SOURCE = "aynı kaynak dosyayı kullanıyor"
MUTED_CLASSES = ("kontrol kanalı", SAME_SOURCE, "muhtemelen Ctrl+D yedeği", "kontrol et")


def muted_tag(cls: tuple) -> str:
    """Yapı ağacındaki etiket: 'aynı kaynak dosyayı kullanıyor: VOKAL' ya da sınıf adı."""
    return f"{cls[0]}: {cls[2]}" if cls[0] == SAME_SOURCE else cls[0]


def classify_muted(p: dict) -> dict[str, tuple]:
    """Muted track id -> (sınıf, gerekçe[, eşleşen track]). Silme önerisi değil, sadece
    sınıflandırma. Audio track'te aynı dosya = "aynı kaynak dosyayı kullanıyor" (orijinal kaynak
    olabilir); MIDI/Simpler'da aynı sample ya da benzer zincir = "muhtemelen Ctrl+D yedeği"."""
    sources = {s["source_id"] for s in sidechains(p)}
    tracks = [t for t in p["tracks"] if not t["is_group"]]
    active = [t for t in tracks if not t["muted"]]

    def samples(t: dict) -> set[str]:
        s = {_sample_name(d.get("sample")) for d, _ in _walk(t["devices"]) if d.get("sample")}
        s |= {_sample_name(f) for f in t.get("clip_files") or []}
        return {x for x in s if x}

    def classes(t: dict) -> list[str]:
        return [d["class"] for d in t["devices"]]

    out: dict[str, tuple[str, str]] = {}
    for t in tracks:
        if not t["muted"]:
            continue
        if t["id"] in sources:
            users = sorted({s["track"] for s in sidechains(p) if s["source_id"] == t["id"]})
            out[t["id"]] = ("kontrol kanalı", f"sidechain kaynağı ({len(users)} track)")
            continue
        mine, cm = samples(t), classes(t)
        same_sample = next(((a, sorted(mine & samples(a))[0]) for a in active
                            if mine & samples(a)), None)
        if same_sample and t.get("type") == "audio":
            # audio track: orijinal kaynak dosya da olabilir, yedek denmez
            out[t["id"]] = (SAME_SOURCE, f"{same_sample[0]['name']}, dosya: {same_sample[1]}",
                            same_sample[0]["name"])
            continue
        if same_sample:
            out[t["id"]] = ("muhtemelen Ctrl+D yedeği",
                            f"{same_sample[0]['name']} ile aynı sample: {same_sample[1]}")
            continue
        best_ratio, best = 0.0, None
        if len(cm) >= 3:
            for a in active:
                ratio = difflib.SequenceMatcher(a=cm, b=classes(a), autojunk=False).ratio()
                if ratio > best_ratio:
                    best_ratio, best = ratio, a
        if best is not None and best_ratio >= 0.85:
            out[t["id"]] = ("muhtemelen Ctrl+D yedeği",
                            f"{best['name']} ile zincir %{round(best_ratio * 100)} benzer")
        else:
            out[t["id"]] = ("kontrol et", "eşleşme yok")
    return out


# --- kompakt rapor -----------------------------------------------------------------------------

DETAILS = ("key", "full", "chains")


def select_tracks(p: dict, track: str) -> list[dict]:
    """Ada göre track (büyük/küçük harf duyarsız); grupsa alt track'leriyle. Bulamazsa hata."""
    want = track.strip().lower()
    roots = [t for t in _all_tracks(p) if (t["name"] or "").strip().lower() == want]
    if not roots:
        names = [t["name"] for t in _all_tracks(p)]
        close = difflib.get_close_matches(track, names, n=5, cutoff=0.4)
        raise ValueError(f"'{track}' adlı track yok." + (f" Yakın: {', '.join(close)}" if close else ""))
    return roots


def _subtree_ids(p: dict, roots: list[dict]) -> set[str]:
    children: dict[str | None, list[dict]] = {}
    for t in p["tracks"]:
        children.setdefault(t["group_id"], []).append(t)
    out: set[str] = set()
    stack = list(roots)
    while stack:
        t = stack.pop()
        out.add(t["id"])
        stack += children.get(t["id"], [])
    return out


def _cache_note(p: dict) -> str:
    c = p.get("cache") or {}
    src = c.get("from")
    head = ("Hızlı okuma: parametre değerleri okunmadı. Device On otomasyonu, sidechain ve audio "
            "clip dosyaları ")
    if not src:
        txt = head + "için tam snapshot yok; "
    else:
        txt = head + f"son tam snapshot'tan ({src}): {c.get('devices_from_cache')}/{c.get('devices')} cihaz; "
    txt += f"{c.get('devices_live', 0)} yeni cihaz canlı okundu"
    if c.get("devices_unknown"):
        txt += f", {c['devices_unknown']} cihazda bu bilgiler BİLİNMİYOR"
    if c.get("audio_tracks_unknown"):
        txt += f", {c['audio_tracks_unknown']} audio track'in dosyaları bilinmiyor"
    return txt + "."


def compact_report(p: dict, *, saved_path: Path | None = None, raw_chars: int | None = None,
                   detail: str = "key", calls: int | None = None, track: str | None = None,
                   notes: list[str] | None = None) -> str:
    """detail: "key" = cihaz başına önemli parametreler (rules/snapshot.json key_params, nötr
    değerler atılmış), "full" = inactive olmayan tüm parametreler (filtresiz), "chains" = sadece
    zincirler. track: sadece o track (grupsa alt track'leriyle). notes: başlık altına satırlar."""
    if detail not in DETAILS:
        raise ValueError(f"detail şunlardan biri olmalı: {', '.join(DETAILS)}")
    if p.get("mode") == "chains" and detail != "chains":
        raise ValueError("Bu okuma hızlı moddaydı (parametre yok); sadece detail='chains'.")
    rules = load_rules()
    muted = classify_muted(p)
    only_ids = _subtree_ids(p, select_tracks(p, track)) if track else None
    only_names = ({t["name"] for t in _all_tracks(p) if t["id"] in only_ids}
                  if only_ids is not None else None)
    lines: list[str] = []
    n_tracks = len(p["tracks"])
    scale = f", {p['scale']}" if p.get("scale") else ""
    lines.append(f"# {p['name']} — {_fmt_num(p['tempo'])} BPM, {p['time_signature']}{scale}"
                 f" | {n_tracks} track, {len(p['returns'])} return, {p['scenes']} scene, "
                 f"{len(p['locators'])} locator")
    if track:
        lines.append(f"Sadece: {track} ({len(only_ids)} track)")
    lines += notes or []
    if p.get("locators") and not track:
        lines.append("Locator: " + ", ".join(f"{l['name']} {l['time']}" for l in p["locators"]))
    if saved_path:
        lines.append(f"Tam JSON: {saved_path}")
    lines.append(LEGEND_CHAINS if detail == "chains" else LEGEND_FULL if detail == "full" else LEGEND)
    if p.get("mode") == "chains":
        lines.append(_cache_note(p))
    elif not p.get("params_read", True):
        lines.append("DİKKAT: parametreler okunmadı (hızlı mod): sidechain, otomasyon ve "
                     "parametre satırları yok.")
    lines.append("")
    lines.append("## Yapı")

    by_group: dict[str | None, list[dict]] = {}
    for t in p["tracks"]:
        by_group.setdefault(t["group_id"], []).append(t)

    def emit(t: dict, depth: int) -> None:
        ind = "  " * depth
        tags = []
        if t["kind"] in ("return", "main"):
            tags.append(t["kind"])
        elif t["is_group"]:
            tags.append("grup")
        elif t["type"]:
            tags.append(t["type"])
        if t["muted"]:
            cls = muted.get(t["id"])
            tags.append(f"MUTED: {muted_tag(cls)}" if cls else "MUTED")
        if t.get("state") and t["state"] not in ("muted",):
            tags.append(t["state"])
        if t.get("output") and t["output"] not in ("Main", "Master") and not t["group_id"]:
            tags.append(f"→ {t['output']}")
        head = f"{ind}{t['name']} [{', '.join(tags)}]"
        extra = " ".join(x for x in (_mixer_text(t), _clip_text(t)) if x)
        if extra:
            head += " " + extra
        lines.append(head)
        if t["devices"]:
            lines.append(f"{ind}  ⤷ {chain_text(t['devices'], rules)}")
            if detail != "chains":
                for pl in _param_lines(t, rules, detail):
                    lines.append(f"{ind}    {pl}")
        for child in by_group.get(t["id"], []):
            emit(child, depth + 1)

    if only_ids is None:
        for t in by_group.get(None, []):
            emit(t, 0)
        for t in p["returns"] + ([p["main"]] if p.get("main") else []):
            emit({**t, "group_id": None}, 0)
    else:
        # seçilen kökler (alt track'leri emit içinde gelir); başka seçili grubun altındakiler atlanır
        for t in _all_tracks(p):
            if t["id"] in only_ids and t.get("group_id") not in only_ids:
                emit({**t, "group_id": None} if t["kind"] != "track" else t, 0)

    lines.append("")
    lines.append("## Sidechain")
    lines += sidechain_section(p, rules, only_names)

    lines.append("")
    lines.append("## Muted track'ler (sınıflandırma, silme önerisi değil)")
    names = {t["id"]: t["name"] for t in p["tracks"]}
    groups: dict[str, list[str]] = {}
    shown = {tid: c for tid, c in muted.items() if only_ids is None or tid in only_ids}
    for tid, cls in shown.items():
        groups.setdefault(cls[0], []).append(f"{names[tid]} ({cls[1]})")
    for cls in MUTED_CLASSES:
        if groups.get(cls):
            lines.append(f"{cls}: " + "; ".join(groups[cls]))
    if not shown:
        lines.append("Yok.")

    lines.append("")
    lines.append("## Özet")
    st_count = {"kapalı": [], "oto-açılır": [], "oto-kapanır": []}
    vst = set()
    n_dev = 0
    for t in _all_tracks(p):
        if only_ids is not None and t["id"] not in only_ids:
            continue
        for d, _ in _walk(t["devices"]):
            n_dev += 1
            st = device_status(d)
            if st:
                st_count[st].append(f"{t['name']}/{d['class']}")
            if _is_plugin(d, rules):
                vst.add(d["class"])
    off = len(st_count["kapalı"]) + len(st_count["oto-açılır"])
    lines.append(f"{n_dev} cihaz. Şu an kapalı {off}: {len(st_count['oto-açılır'])} otomasyonla açılıyor, "
                 f"{len(st_count['kapalı'])} kapalı (otomasyonsuz). "
                 f"Açık ama Device On otomasyonlu: {len(st_count['oto-kapanır'])}.")
    if st_count["kapalı"]:
        lines.append("Kapalı (otomasyonsuz): " + ", ".join(st_count["kapalı"]))
    if vst:
        lines.append("VST/AU: " + ", ".join(sorted(vst)))
    if raw_chars is not None:
        lines.append(f"Boyut: ham veri {raw_chars:,} karakter → bu rapor ~{{report_chars}} karakter"
                     + (f" ({calls} REST çağrısı)" if calls else ""))
    text = "\n".join(lines)
    return text.replace("{report_chars}", f"{len(text):,}")


# --- diff --------------------------------------------------------------------------------------

def _track_keys(p: dict) -> dict[str, dict]:
    """Track'leri ada göre anahtarla (Live ID'leri set yeniden açılınca değişir)."""
    out: dict[str, dict] = {}
    for t in _all_tracks(p):
        key = f"{t['kind']}:{t['name']}"
        n = 2
        while key in out:
            key = f"{t['kind']}:{t['name']}#{n}"
            n += 1
        out[key] = t
    return out


def _num_changed(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return not math.isclose(a, b, rel_tol=1e-3, abs_tol=1e-4)
    return a != b


def _diff_devices(old: list[dict], new: list[dict], where: str, rules: dict, out: list[str],
                  auto: _AutoCount | None = None) -> None:
    """İki cihaz listesini sınıf sırasına göre hizala, eklenen/silinen/değişeni yaz."""
    auto = auto if auto is not None else _AutoCount()
    a = [d["class"] + "|" + d["name"] for d in old]
    b = [d["class"] + "|" + d["name"] for d in new]
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for d_old, d_new in zip(old[i1:i2], new[j1:j2]):
                _diff_device(d_old, d_new, where, rules, out, auto)
            continue
        if op == "replace" and (i2 - i1) == (j2 - j1):
            # aynı yerde farklı ad/sınıf: aynı sınıfsa yeniden adlandırma say
            for d_old, d_new in zip(old[i1:i2], new[j1:j2]):
                if d_old["class"] == d_new["class"]:
                    out.append(f"{where}: {d_old['name']} → adı {d_new['name']} oldu")
                    _diff_device(d_old, d_new, where, rules, out, auto)
                else:
                    out.append(f"{where}: - {d_old['name']}  + {d_new['name']}")
            continue
        for d in old[i1:i2]:
            out.append(f"{where}: - cihaz silindi: {d['name']}")
        for j, d in enumerate(new[j1:j2]):
            pos = j1 + j
            before = new[pos - 1]["name"] if pos > 0 else "baş"
            out.append(f"{where}: + cihaz eklendi: {_device_label(d, rules)} ({before} sonrası)")


class _AutoCount:
    """İki snapshot'ta da otomasyonlu olup değeri farklı okunan parametre sayısı.
    Bu fark playhead'in konumuna bağlıdır, gerçek değişiklik sayılmaz."""

    def __init__(self) -> None:
        self.n = 0


def _diff_device(a: dict, b: dict, where: str, rules: dict, out: list[str],
                 auto: _AutoCount | None = None) -> None:
    auto = auto if auto is not None else _AutoCount()
    label = f"{where} / {b['name']}"
    oa, ob = bool(_device_on_auto(a)), bool(_device_on_auto(b))
    if oa != ob:
        out.append(f"{label}: Device On otomasyonu {'eklendi' if ob else 'kalktı'}"
                   f" ({'açık' if a['on'] else 'kapalı'} → {'açık' if b['on'] else 'kapalı'})")
    elif a["on"] != b["on"]:
        if oa:  # ikisinde de otomasyonlu: açık/kapalı playhead'e bağlı
            auto.n += 1
        else:
            out.append(f"{label}: durum {'açık' if a['on'] else 'kapalı'} → "
                       f"{'açık' if b['on'] else 'kapalı'}")
    if a.get("playback_mode") and b.get("playback_mode") and             a["playback_mode"] != b["playback_mode"]:
        out.append(f"{label}: mod {a['playback_mode']} → {b['playback_mode']}")
    if a.get("sample") != b.get("sample"):
        out.append(f"{label}: sample {_sample_name(a.get('sample'))} → {_sample_name(b.get('sample'))}")
    sca, scb = a.get("sidechain"), b.get("sidechain")
    if (sca or {}).get("channel") != (scb or {}).get("channel") or \
            (sca or {}).get("source_name") != (scb or {}).get("source_name"):
        fa = f"{sca.get('source_name')} {sca.get('channel')}" if sca else "yok"
        fb = f"{scb.get('source_name')} {scb.get('channel')}" if scb else "yok"
        out.append(f"{label}: SIDECHAIN {fa} → {fb}")
    def keyed(params: list[dict]) -> dict[tuple, dict]:
        # aynı adlı parametreler olabilir (M4L LFO'da iki "Rate"): (ad, sıra) ile anahtarla
        out, seen = {}, {}
        for prm in params:
            n = seen[prm["name"]] = seen.get(prm["name"], 0) + 1
            out[(prm["name"], n)] = prm
        return out

    pa = keyed(a["params"])
    changes = []
    for k, p in keyed(b["params"]).items():
        q = pa.get(k)
        if q is None or p["name"] == "Device On":
            continue
        short = rules['param_short'].get(p['name'], p['name']) or p['name']
        aq, ap = bool(q.get("automation")), bool(p.get("automation"))
        value_changed = _num_changed(q.get("value"), p.get("value"))
        if aq != ap:  # otomasyon eklendi/kalktı: gerçek değişiklik
            txt = f"{p['name']} otomasyon {'eklendi' if ap else 'kalktı'}"
            if value_changed:
                txt += f" ({fmt_value(q)} → {fmt_value(p)})"
            changes.append(txt)
        elif value_changed and aq:  # ikisinde de otomasyonlu: playhead'e bağlı
            auto.n += 1
        elif value_changed:
            changes.append(f"{short} {fmt_value(q)} → {fmt_value(p)}")
        elif q.get("state") != p.get("state"):
            changes.append(f"{p['name']} {q.get('state') or 'active'} → {p.get('state') or 'active'}")
    if changes:
        out.append(f"{label}: " + ", ".join(changes))
    for key in ("chains", "return_chains", "drum_pads"):
        ca = {c["name"]: c for c in a.get(key) or []}
        cb = {c["name"]: c for c in b.get(key) or []}
        for name in ca.keys() - cb.keys():
            out.append(f"{label}: - chain silindi: {name}")
        for name in cb.keys() - ca.keys():
            out.append(f"{label}: + chain eklendi: {name}: {chain_text(cb[name]['devices'], rules)}")
        for name in ca.keys() & cb.keys():
            _diff_devices(ca[name]["devices"], cb[name]["devices"], f"{label}>{name}", rules, out,
                          auto)


def _resolve_sidechains(p: dict) -> None:
    """Sidechain kaynak ID'lerini ada çevir (ID'ler oturuma bağlı, ad kalıcı)."""
    by_id = {t["id"]: t["name"] for t in _all_tracks(p)}
    for t in _all_tracks(p):
        for d, _ in _walk(t["devices"]):
            if d.get("sidechain"):
                d["sidechain"]["source_name"] = by_id.get(d["sidechain"]["source_id"],
                                                          f"id {d['sidechain']['source_id']}")


def diff(old: dict, new: dict, auto: _AutoCount | None = None) -> list[str]:
    """Gerçek değişiklikler. İki snapshot'ta da otomasyonlu olan parametrelerin (Device On,
    mixer vol/pan, tempo dahil) değer farkı listelenmez, `auto.n`'de sayılır: playhead'e bağlı.
    Otomasyon eklenmesi/kaldırılması gerçek değişikliktir ve listelenir."""
    auto = auto if auto is not None else _AutoCount()
    rules = load_rules()
    _resolve_sidechains(old)
    _resolve_sidechains(new)
    out: list[str] = []
    set_auto_a, set_auto_b = set(old.get("set_automation") or []), set(new.get("set_automation") or [])
    for k in ("tempo", "time_signature", "scale"):
        if old.get(k) != new.get(k):
            if k == "tempo" and "tempo" in set_auto_a and "tempo" in set_auto_b:
                auto.n += 1
                continue
            out.append(f"Set: {k} {old.get(k)} → {new.get(k)}")
    for k in sorted(set_auto_a ^ set_auto_b):
        out.append(f"Set: {k} otomasyonu {'eklendi' if k in set_auto_b else 'kalktı'}")
    lo = {l["name"] for l in old.get("locators", [])}
    ln = {l["name"] for l in new.get("locators", [])}
    if lo != ln:
        out.append(f"Locator: + {sorted(ln - lo)} - {sorted(lo - ln)}")
    ta, tb = _track_keys(old), _track_keys(new)
    for k in ta.keys() - tb.keys():
        out.append(f"- track silindi: {ta[k]['name']}")
    for k in tb.keys() - ta.keys():
        t = tb[k]
        out.append(f"+ track eklendi: {t['name']} [{t['type']}] ⤷ {chain_text(t['devices'], rules)}")
    names_a = {t["id"]: t["name"] for t in _all_tracks(old)}
    names_b = {t["id"]: t["name"] for t in _all_tracks(new)}
    for k in [k for k in tb if k in ta]:
        a, b = ta[k], tb[k]
        where = b["name"]
        ma, mb = set(a.get("mixer_automation") or []), set(b.get("mixer_automation") or [])
        for m in sorted(ma ^ mb):
            out.append(f"{where}: mixer {m} otomasyonu {'eklendi' if m in mb else 'kalktı'}")
        if a["muted"] != b["muted"]:
            out.append(f"{where}: {'MUTE edildi' if b['muted'] else 'mute kaldırıldı'}")
        ga, gb = names_a.get(a["group_id"]), names_b.get(b["group_id"])
        if ga != gb:
            out.append(f"{where}: grup {ga or '-'} → {gb or '-'}")
        if _num_changed(a.get("volume_db"), b.get("volume_db")):
            if "gainDb" in ma and "gainDb" in mb:
                auto.n += 1
            else:
                out.append(f"{where}: vol {_fmt_num(a['volume_db'])} → {_fmt_num(b['volume_db'])}dB")
        if _num_changed(a.get("pan"), b.get("pan")):
            if "pan" in ma and "pan" in mb:
                auto.n += 1
            else:
                out.append(f"{where}: pan {fmt_value({'value': a['pan'], 'unit': 'pan'})} → "
                           f"{fmt_value({'value': b['pan'], 'unit': 'pan'})}")
        sa = {s["return"]: s["db"] for s in a.get("sends") or []}
        for s in b.get("sends") or []:
            if _num_changed(sa.get(s["return"]), s["db"]):
                out.append(f"{where}: send {s['return']} {sa.get(s['return'])} → {s['db']}dB")
        if a.get("output") != b.get("output"):
            out.append(f"{where}: çıkış {a.get('output')} → {b.get('output')}")
        if a.get("arr_clips") != b.get("arr_clips") or a.get("session_clips") != b.get("session_clips"):
            out.append(f"{where}: clip arr {a.get('arr_clips')}→{b.get('arr_clips')}, "
                       f"ses {a.get('session_clips')}→{b.get('session_clips')}")
        _diff_devices(a["devices"], b["devices"], where, rules, out, auto)
    return out


def diff_projects(old: dict, new: dict, head: str) -> str:
    auto = _AutoCount()
    changes = diff(old, new, auto)
    tail = (f"Otomasyonlu, playhead'e bağlı değer farkı: {auto.n} parametre "
            "(gerçek değişiklik sayılmadı)")
    if not changes:
        return head + "\nDeğişiklik yok.\n" + tail
    return head + f" ({len(changes)} değişiklik)\n" + "\n".join(changes) + "\n" + tail


def diff_report(old_path: Path, new_path: Path) -> str:
    old, new = load(old_path)["project"], load(new_path)["project"]
    return diff_projects(old, new, f"# Diff {old['name']}: {old_path.stem} → {new_path.stem}")
