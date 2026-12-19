"""An MCP server behind OAuth and its authorization server, for the desktop's sign-in E2E: the integration
suite's stand-ins (tests/integration/test_tools_mcp_manage.py AuthServer, mcp_servers/server.py), started
together. Prints one JSON line {"mcp": url, "auth": url}; stops both when stdin closes."""

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[6]
sys.path.insert(0, str(REPO))

from tests.integration.test_tools_mcp_manage import SERVER, AuthServer  # noqa: E402


def main() -> None:
    auth = AuthServer()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = subprocess.Popen([sys.executable, str(SERVER), "--mode", "tools,auth", "--http", str(port)],
                              stdout=subprocess.PIPE, text=True, env={**os.environ, "AUTH_SERVER": auth.url})
    try:
        assert server.stdout is not None and server.stdout.readline().startswith("listening")
        print(json.dumps({"mcp": f"http://127.0.0.1:{port}/mcp", "auth": auth.url}), flush=True)
        sys.stdin.read()
    finally:
        server.kill()
        server.wait()
        auth.httpd.shutdown()


if __name__ == "__main__":
    main()
