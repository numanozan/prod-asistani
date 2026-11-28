"""Prod Asistanı MCP hub. Şimdilik sadece bağlantı testi için `ping` tool'u var."""

from datetime import datetime

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("prod-asistani")


@mcp.tool()
def ping() -> str:
    """Hub'ın ayakta olduğunu doğrular."""
    return f"pong - prod-asistani hub çalışıyor ({datetime.now():%Y-%m-%d %H:%M:%S})"


def main() -> None:
    mcp.run()  # stdio


if __name__ == "__main__":
    main()
