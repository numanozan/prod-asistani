"""project_snapshot / project_diff uçtan uca testi (Claude Desktop'ı yeniden başlatmadan).

Hub'ı ayrı bir süreç olarak stdio MCP server'ı şeklinde başlatır, Claude Desktop'ın yaptığı gibi
tool'ları MCP üzerinden çağırır. Live'da sadece okuma yapılır.

Çalıştır:  uv run --no-sync python scripts/test_snapshot.py [detail] [--twice]
  detail: key (varsayılan) / full / chains
  --twice: iki snapshot alıp project_diff çağırır (Live'da hiçbir şey değişmediyse diff boş olmalı)
Rapor scripts/ yanına değil, snapshots/<set>/ altına _last_report.txt olarak da yazılır.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import anyio
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

ROOT = Path(__file__).resolve().parent.parent


async def main(detail: str, twice: bool) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "hub.server"], cwd=str(ROOT))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        names = [t.name for t in (await session.list_tools()).tools]
        assert "project_snapshot" in names and "project_diff" in names, names

        async def progress(done, total, message):
            print(f"  ilerleme: {message} {int(done)}/{int(total or 0)}", file=sys.stderr)

        runs = 2 if twice else 1
        report = ""
        for i in range(runs):
            t = time.time()
            res = await session.call_tool("project_snapshot", {"detail": detail},
                                          read_timeout_seconds=600, progress_callback=progress)
            report = res.content[0].text
            print(f"snapshot {i + 1}: {time.time() - t:.1f} sn, {len(report):,} karakter",
                  file=sys.stderr)
            if report.startswith("HATA"):
                print(report)
                return
        out = ROOT / "snapshots" / "_last_report.txt"
        out.write_text(report, encoding="utf-8")
        print(report)
        if twice:
            diff = (await session.call_tool("project_diff", {})).content[0].text
            print("\n" + diff)
        # bilinmeyen parametre reddedilmeli
        bad = await session.call_tool("project_diff", {"setname": "x"})
        assert bad.is_error, "bilinmeyen parametre kabul edildi"


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    anyio.run(main, args[0] if args else "key", "--twice" in sys.argv)
