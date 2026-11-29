"""project_snapshot / status / report / diff uçtan uca testi (Claude Desktop'ı yeniden başlatmadan).

Hub'ı ayrı bir süreç olarak stdio MCP server'ı şeklinde başlatır, tool'ları Claude Desktop'ın
yaptığı gibi MCP üzerinden çağırır. Live'da SADECE OKUMA yapılır.

Çalıştır:  uv run --no-sync python scripts/test_snapshot.py [--no-full]
  --no-full: arka plan tam okumasını atla (sadece chains + diskteki snapshot'la testler)
  --set <klasör>: diff/nötr/Simpler testleri bu set'in son snapshot'ıyla (ör. --set zug; diff testi
                  otomasyonlu parametre ister, boş şablonda çalışmaz)

Adımlar:
 1. detail="chains" süresi ve rapor boyutu (hedef <10 sn)
 2. project_snapshot() -> hemen dönmeli; ikinci çağrı reddedilmeli; okuma sürerken
    project_report önceki snapshot'ı kullanmalı; status birkaç kez; bitince report key + KICK GRP
 3. diff: kayıtlı snapshot'ın kopyasında (a) otomasyonlu parametre değeri, (b) otomasyonsuz
    parametre değeri, (c) otomasyon durumu değişir -> sadece (b) ve (c) listelenmeli
 4. nötr filtre ve skala başlığı kontrolleri
Raporlar snapshots/_test/ altına yazılır.
"""

from __future__ import annotations

import copy
import sys
import time
from pathlib import Path

import anyio
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from hub import snapshot  # noqa: E402

OUT = ROOT / "snapshots" / "_test"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    results.append((name, ok, info))
    print(f"[{'OK' if ok else 'HATA'}] {name} {info}", file=sys.stderr)


def save(name: str, text: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}.txt").write_text(text, encoding="utf-8")


async def call(session: ClientSession, tool: str, args: dict | None = None) -> tuple[str, float]:
    t = time.time()
    res = await session.call_tool(tool, args or {}, read_timeout_seconds=600)
    return res.content[0].text, time.time() - t


async def mcp_tests(full: bool) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "hub.server"], cwd=str(ROOT))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        names = {t.name for t in (await session.list_tools()).tools}
        for n in ("project_snapshot", "project_snapshot_status", "project_report", "project_diff"):
            check(f"tool var: {n}", n in names)

        # 1. chains
        for i in range(2):
            rep, dt = await call(session, "project_snapshot", {"detail": "chains"})
            save(f"chains_{i + 1}", rep)
            check(f"chains #{i + 1} < 10 sn", dt < 10 and not rep.startswith("HATA"),
                  f"{dt:.1f} sn, {len(rep):,} karakter")
        print(rep.splitlines()[0], file=sys.stderr)

        before = snapshot.latest_completed()
        rep, _ = await call(session, "project_report", {"detail": "key"})
        save("report_key_before", rep)
        check("report key (eski snapshot)", not rep.startswith("HATA"), f"{len(rep):,} karakter")

        if full:
            # 2. arka plan
            msg, dt = await call(session, "project_snapshot", {})
            check("project_snapshot hemen döner", dt < 5 and msg.startswith("Başladı"),
                  f"{dt:.1f} sn: {msg}")
            msg2, _ = await call(session, "project_snapshot", {"detail": "key"})
            check("ikinci okuma reddedildi", msg2.startswith("Zaten çalışıyor"), msg2)
            rep, dt = await call(session, "project_report", {"detail": "key"})
            check("okuma sürerken report önceki snapshot'ı kullanır",
                  "arka planda yeni okuma sürüyor" in rep and before is not None
                  and before.stem[-6:] in rep.replace(":", ""), f"{dt:.2f} sn")
            save("report_during_run", rep)
            t0 = time.time()
            while True:
                await anyio.sleep(15)
                st, _ = await call(session, "project_snapshot_status")
                print(f"  status +{time.time() - t0:.0f} sn: {st.splitlines()[0]}", file=sys.stderr)
                if "çalışan okuma yok" in st or "hata" in st.lower() or time.time() - t0 > 600:
                    break
            save("status_end", st)
            after = snapshot.latest_completed()
            check("tam okuma tamamlandı", after is not None and after != before,
                  f"{time.time() - t0:.0f} sn (status yoklamasıyla), {st}")
            for args, name in (({"detail": "key"}, "report_key"),
                               ({"detail": "key", "track": "KICK GRP"}, "report_kick_grp"),
                               ({"detail": "chains"}, "report_chains"),
                               ({"detail": "full"}, "report_full")):
                rep, dt = await call(session, "project_report", args)
                save(name, rep)
                check(f"project_report {args}", not rep.startswith("HATA"),
                      f"{dt:.2f} sn, {len(rep):,} karakter")
            diff, _ = await call(session, "project_diff", {})
            save("diff_real", diff)
            print(diff[:1500], file=sys.stderr)

        bad = await session.call_tool("project_report", {"trak": "x"})
        check("bilinmeyen parametre reddedildi", bad.is_error)
        rep, _ = await call(session, "project_report", {"track": "YOK BÖYLE"})
        check("olmayan track hata verir", rep.startswith("HATA"), rep[:80])


def _find_param(p: dict, pred) -> tuple[dict, dict] | None:
    for t in snapshot._all_tracks(p):
        for d, _ in snapshot._walk(t["devices"]):
            for prm in d["params"]:
                if pred(d, prm):
                    return d, prm
    return None


def diff_tests() -> None:
    path = snapshot.latest_completed(SET)
    base = snapshot.load(path)["project"]
    new = copy.deepcopy(base)
    # (a) otomasyonlu parametre, (b) otomasyonsuz parametre, (c) otomasyon durumu
    a = _find_param(new, lambda d, q: q.get("automation") and q["name"] != "Device On"
                    and isinstance(q.get("value"), (int, float)))
    b = _find_param(new, lambda d, q: not q.get("automation") and d["class"] == "Compressor"
                    and q["name"] == "Threshold")
    c = _find_param(new, lambda d, q: not q.get("automation") and d["class"] == "Saturator"
                    and q["name"] == "Drive")
    a[1]["value"] = a[1]["value"] * 0.5 + 1  # büyük fark (tolerans %0.1)
    b[1]["value"] = b[1]["value"] - 3
    c[1]["automation"] = "active"
    # Device On: otomasyonlu bir cihazın açık/kapalı farkı da sayılmalı, listelenmemeli
    dev_auto = next(d for t in snapshot._all_tracks(new) for d, _ in snapshot._walk(t["devices"])
                    if snapshot._device_on_auto(d))
    dev_auto["on"] = not dev_auto["on"]
    rep = snapshot.diff_projects(copy.deepcopy(base), new, "# test diff")
    save("diff_test", rep)
    print(rep, file=sys.stderr)
    lines = rep.splitlines()
    check("diff (a) otomasyonlu değer listelenmedi",
          not any(f"{a[0]['name']}:" in ln and a[1]["name"] in ln for ln in lines[1:-1]))
    check("diff (b) otomasyonsuz değer listelendi",
          any("Thr" in ln and b[0]["name"] in ln for ln in lines))
    check("diff (c) otomasyon eklendi listelendi",
          any("Drive otomasyon eklendi" in ln for ln in lines))
    check("diff Device On (otomasyonlu) listelenmedi",
          not any("durum" in ln and dev_auto["name"] in ln for ln in lines))
    check("diff özet satırı 2 parametre", lines[-1].startswith(
        "Otomasyonlu, playhead'e bağlı değer farkı: 2 parametre"), lines[-1])
    check("diff 2 değişiklik", "(2 değişiklik)" in lines[0], lines[0])


def neutral_tests() -> None:
    rules = snapshot.load_rules()
    n = snapshot.is_neutral
    cases = [
        ({"name": "Output", "value": 0, "unit": "dB"}, "Saturator", True),
        ({"name": "Output", "value": -2, "unit": "dB"}, "Saturator", False),
        ({"name": "Output", "value": 0, "unit": "dB", "automation": "active"}, "Saturator", False),
        ({"name": "S/C Gain", "value": 0, "unit": "dB"}, "Compressor", False),
        ({"name": "1 Gain A", "value": 0, "unit": "dB"}, "EQ Eight", False),
        ({"name": "Gain Reduction", "value": 0, "unit": "dB"}, "Compressor", False),
        ({"name": "Makeup", "value": 0, "unit": "dB"}, "Compressor", False),
        ({"name": "Pan", "value": 0, "unit": "pan"}, "Simpler", True),
        ({"name": "Pan", "value": 0.2, "unit": "pan"}, "Simpler", False),
        ({"name": "Dry/Wet", "value": 100, "unit": "%"}, "Saturator", True),
        ({"name": "Dry/Wet", "value": 100, "unit": "%"}, "Reverb", False),
        ({"name": "Dry/Wet", "value": 100, "unit": "%"}, "Delay", False),
        ({"name": "Dry Wet", "value": 100, "unit": "%"}, "Echo", False),
        ({"name": "Dry/Wet", "value": 74, "unit": "%"}, "Saturator", False),
    ]
    bad = [(p, cls) for p, cls, want in cases if n(p, cls, rules) != want]
    check("nötr kural tablosu", not bad, str(bad) if bad else f"{len(cases)} durum")

    path = snapshot.latest_completed(SET)
    p = snapshot.load(path)["project"]
    key = snapshot.compact_report(p, detail="key")
    full = snapshot.compact_report(p, detail="full")
    param_lines = [ln for ln in key.splitlines() if ln.startswith("    ") and ":" in ln
                   and "⤷" not in ln]
    import re
    out0 = [ln for ln in param_lines if re.search(r"(?<![\w/])Out 0dB(?!\*)", ln)]
    check("key: 'Out 0dB' satırı yok", not out0, out0[:3])
    wet100 = [ln for ln in param_lines if "Wet 100%" in ln and not re.search(
        r"(Reverb|Delay|Echo|Chorus)", ln.split(":")[0])]
    check("key: zaman tabanlı olmayanda 'Wet 100%' yok", not wet100, wet100[:3])
    rev = [ln for ln in param_lines if re.search(r"(Reverb|Delay)[#\d]*(\[.*\])?:", ln)]
    check("key: Reverb/Delay satırlarında Wet var", rev and all("Wet" in ln for ln in rev),
          f"{len(rev)} satır")
    check("full: filtre uygulanmaz ('Out 0dB' var)", "Out 0dB" in full)
    # cihaz asla düşmez: chains satırındaki cihaz sayısı key ve full'de aynı
    check("key ve full aynı zincir satırları",
          [ln for ln in key.splitlines() if "⤷" in ln] == [ln for ln in full.splitlines() if "⤷" in ln])
    head = key.splitlines()[0]
    # skala Live'ın set skalasından gelir (scale_mode kapalıysa alan yok, başlıkta da yok)
    want = f", {p['scale']} |" if p.get("scale") else " |"
    check("skala başlığı Live'daki set skalasıyla aynı", want in head.split("BPM, ")[1][3:] or
          (not p.get("scale") and head.split("BPM, ")[1].startswith("4/4 |")), head)


def effectless_tests() -> None:
    """Simpler etkisiz değer kuralları (rules/snapshot.json effectless), sadece key raporu."""
    rules = snapshot.load_rules()

    def sim(**vals) -> dict:
        base = {"S Start": (0, "%"), "S Length": (100, "%"), "Transpose": (0, "semitones"),
                "Detune": (0, "cents"), "Pe On": ("On", None), "Pe < Env": (0, "semitones"),
                "Pe Decay": (600, "ms"), "F On": ("On", None), "Filter Type": ("Lowpass", None),
                "Filter Freq": (22000, "Hz"), "Filter Res": (0, "%"), "Trigger Mode": ("Trigger", None),
                "Volume": (-12, "dB")}
        auto = vals.pop("auto", ())
        for k, v in vals.items():
            base[k.replace("_", " ")] = (v, base[k.replace("_", " ")][1])
        return {"class": "Simpler", "params": [
            {"name": n, "value": v, **({"unit": u} if u else {}),
             **({"automation": "active"} if n in auto else {})} for n, (v, u) in base.items()]}

    gone = snapshot.effectless_names
    all_quiet = {"S Start", "S Length", "Transpose", "Detune", "Pe On", "Pe < Env", "Pe Decay",
                 "F On", "Filter Type", "Filter Freq", "Filter Res", "Trigger Mode"}
    cases = [
        ("hepsi etkisiz", sim(), all_quiet),
        ("S Start 5% -> S Start/Length yazılır", sim(**{"S_Start": 5}), all_quiet - {"S Start", "S Length"}),
        ("Transpose -7 -> sadece Tr yazılır", sim(Transpose=-7), all_quiet - {"Transpose"}),
        ("Pe < Env 12 -> Pe grubu yazılır", sim(**{"Pe_<_Env": 12}),
         all_quiet - {"Pe On", "Pe < Env", "Pe Decay"}),
        ("Filter Freq 15 kHz -> filtre grubu yazılır", sim(Filter_Freq=15000),
         all_quiet - {"F On", "Filter Type", "Filter Freq", "Filter Res"}),
        ("Highpass -> filtre grubu yazılır", sim(Filter_Type="Highpass"),
         all_quiet - {"F On", "Filter Type", "Filter Freq", "Filter Res"}),
        ("FFreq 20 kHz sınırda etkisiz", sim(Filter_Freq=20000), all_quiet),
        ("Gate -> Trigger Mode yazılır", sim(Trigger_Mode="Gate"), all_quiet - {"Trigger Mode"}),
        ("otomasyonlu Detune yazılır", sim(auto=("Detune",)), all_quiet - {"Detune"}),
    ]
    bad = [name for name, d, want in cases if gone(d, rules) != want]
    check("Simpler etkisiz kural tablosu", not bad, str(bad) if bad else f"{len(cases)} durum")
    check("Volume hiçbir durumda atılmaz", all("Volume" not in gone(d, rules) for _, d, _ in cases))


if __name__ == "__main__":
    full = "--no-full" not in sys.argv
    SET = sys.argv[sys.argv.index("--set") + 1] if "--set" in sys.argv else None
    anyio.run(mcp_tests, full)
    diff_tests()
    neutral_tests()
    effectless_tests()
    print("\n" + "\n".join(f"{'OK  ' if ok else 'HATA'} {n} {i}" for n, ok, i in results))
