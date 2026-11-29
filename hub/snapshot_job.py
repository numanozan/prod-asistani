"""Tam snapshot okumasını arka planda çalıştırır (Claude.ai köprüsü tool çağrısını ~140 sn'de keser).

Akış:
- start(): kilit alır, okumayı ayrı bir thread'de başlatır, hemen döner.
- İlerleme snapshots/_status.json'da (her REST batch'inde güncellenir = heartbeat).
- Bitince snapshot önce .tmp dosyasına yazılır, sonra taşınır (snapshot.save). Yarım okuma asla
  "son snapshot" olmaz.
- Aynı anda tek okuma: snapshots/_snapshot.lock (O_EXCL ile oluşturulur). Hub süreci okuma
  ortasında kapanırsa kilit kalır; heartbeat STALE_S saniyeden eskiyse kilit bayat sayılıp alınır.
  Kilit dosya tabanlı olduğu için ayrı süreçte açılan test hub'ı da Desktop'taki hub ile çakışmaz.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from typing import Any

from adapters.producer_pal import BridgeError, ProducerPal, safe_set_name
from hub import snapshot

STATUS_PATH = snapshot.SNAPSHOT_DIR / "_status.json"
LOCK_PATH = snapshot.SNAPSHOT_DIR / "_snapshot.lock"
STALE_S = 180  # bu kadar süre heartbeat gelmezse çalışan okuma ölmüş sayılır
DEFAULT_ESTIMATE_S = 120

_mutex = threading.Lock()


def read_status() -> dict[str, Any]:
    try:
        return json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_status(st: dict[str, Any]) -> None:
    snapshot.SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_PATH.with_name(STATUS_PATH.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    for _ in range(5):  # Windows: okuyan biri varken replace kısa süre reddedilebilir
        try:
            os.replace(tmp, STATUS_PATH)
            return
        except PermissionError:
            time.sleep(0.05)
    tmp.unlink(missing_ok=True)


def is_running(st: dict[str, Any] | None = None) -> bool:
    st = read_status() if st is None else st
    return bool(st.get("running")) and time.time() - st.get("heartbeat", 0) < STALE_S


def _acquire_lock() -> bool:
    snapshot.SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(LOCK_PATH, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            if is_running():
                return False
            LOCK_PATH.unlink(missing_ok=True)  # bayat kilit (okuyan süreç ölmüş)
    return False


def _release_lock() -> None:
    LOCK_PATH.unlink(missing_ok=True)


def estimate_s(st: dict[str, Any] | None = None) -> int:
    st = read_status() if st is None else st
    return int((st.get("last_completed") or {}).get("duration_s") or DEFAULT_ESTIMATE_S)


def _fmt_s(s: float) -> str:
    return f"~{max(1, round(s / 60))} dk" if s >= 60 else f"~{int(s)} sn"


def running_text(st: dict[str, Any]) -> str:
    pct = st.get("percent", 0)
    elapsed = time.time() - st.get("started_ts", time.time())
    left = max(0.0, estimate_s(st) - elapsed)
    return (f"çalışıyor, %{pct} ({st.get('stage', '')}), {st.get('set')} okunuyor, "
            f"başlangıç {st.get('started', '?')}, kalan {_fmt_s(left)}")


def start(bridge: ProducerPal) -> str:
    """Tam okumayı arka planda başlat. Mesaj döner; hata varsa 'HATA: ...'."""
    with _mutex:
        st = read_status()
        if is_running(st):
            return f"Zaten çalışıyor: {running_text(st)}. Durum: project_snapshot_status()."
        try:  # hızlı ön kontrol (0.2 sn): köprü ayakta mı, set adı ne
            set_name = bridge.set_name()
        except BridgeError as e:
            return f"HATA: {e}"
        if not _acquire_lock():
            st = read_status()
            return f"Zaten çalışıyor: {running_text(st)}." if st.get("running") else \
                "HATA: snapshot kilidi alınamadı (snapshots/_snapshot.lock)."
        now = time.time()
        st.update({"running": True, "set": set_name, "started": f"{datetime.now():%H:%M:%S}",
                   "started_ts": now, "heartbeat": now, "percent": 0, "stage": "başlıyor",
                   "pid": os.getpid(), "error": None})
        _write_status(st)
    threading.Thread(target=_run, args=(bridge, set_name), daemon=True,
                     name="project_snapshot").start()
    return (f"Başladı: {set_name} tam okuma arka planda, tahmini {_fmt_s(estimate_s(st))}. "
            "İlerleme: project_snapshot_status(). Bitince: project_report(detail=\"key\").")


def _run(bridge: ProducerPal, set_name: str) -> None:
    t0 = time.time()

    def progress(done: int, total: int, label: str) -> None:
        st = read_status()
        st.update({"percent": int(100 * done / max(total, 1)), "stage": label,
                   "heartbeat": time.time()})
        _write_status(st)

    try:
        snap = bridge.snapshot(with_params=True, progress=progress)
        path = snapshot.save(snap, safe_set_name(snap["project"]["name"]))
        st = read_status()
        st.update({"running": False, "percent": 100, "stage": "bitti", "heartbeat": time.time(),
                   "error": None,
                   "last_completed": {"path": str(path), "set": snap["project"]["name"],
                                      "time": f"{snapshot.snapshot_time(path):%Y-%m-%d %H:%M:%S}",
                                      "duration_s": round(time.time() - t0, 1),
                                      "calls": snap["raw"].get("calls")}})
        _write_status(st)
    except Exception as e:  # noqa: BLE001 - hata durum dosyasına yazılır, thread sessiz ölmez
        st = read_status()
        st.update({"running": False, "stage": "hata", "heartbeat": time.time(),
                   "error": f"{type(e).__name__}: {e}",
                   "error_time": f"{datetime.now():%Y-%m-%d %H:%M:%S}"})
        _write_status(st)
    finally:
        _release_lock()


def status_text() -> str:
    st = read_status()
    lines = []
    if is_running(st):
        lines.append("Durum: " + running_text(st) + ".")
    elif st.get("running"):
        lines.append(f"Durum: son okuma yarım kaldı (hub kapanmış olabilir, {st.get('started')} "
                     "başlamıştı). Yeni okuma başlatılabilir.")
    else:
        lines.append("Durum: çalışan okuma yok.")
    if st.get("error") and not is_running(st):
        lines.append(f"Son hata ({st.get('error_time')}): {st['error']}")
    last = snapshot.latest_completed()
    if last:
        lc = st.get("last_completed") or {}
        extra = f", okuma {lc['duration_s']} sn" if lc.get("path") == str(last) else ""
        lines.append(f"Son tamamlanan snapshot: {snapshot.age_text(last)}{extra}.")
    else:
        lines.append("Henüz tamamlanmış snapshot yok.")
    return "\n".join(lines)
