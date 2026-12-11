"""`hermes doctor` as a process: main's sections in main's order, the API Connectivity probes against
a local stand-in for a provider's models endpoint, the summary and exit code those answers make,
and a home and user directory left exactly as they were."""

from __future__ import annotations

import http.server
import os
import re
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

NEW = Path(sys.executable).parent / "hermes"
# main's doctor on a home with a config.yaml and a .env (`_refs/tmp/cli4b/doctor/m-st1.out`).
SECTIONS = [
    "Security Advisories", "MCP Server Security", "Python Environment", "SSL / CA Certificates", "Required Packages",
    "Configuration Files", "Retired Model", "xAI Model Retirement (May 15, 2026)",
    "Session Reset (timers removed Sep 7, 2026)", "Auth Providers", "Dashboard Sign-in", "Directory Structure",
    "Web Surface & Sessions", "Command Installation", "External Tools", "API Connectivity", "Tool Availability",
    "Skills Hub", "Memory Provider", "NeMo Relay Plugins",
]
CONFIG = "model:\n  provider: custom\n  default: m\n  base_url: http://127.0.0.1:9/v1\nnetwork:\n  force_ipv4: true\n"


class Models(http.server.BaseHTTPRequestHandler):
    """`GET <base>/models`: 200 for the key `good`, 401 for any other."""

    def do_GET(self) -> None:
        good = self.path.endswith("/models") and self.headers.get("Authorization") == "Bearer good"
        self.send_response(200 if good else 401)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"data": []}' if good else b'{"error": "invalid"}')

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def endpoint() -> Iterator[str]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Models)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    finally:
        server.shutdown()
        server.server_close()


def _tree(root: Path) -> dict[str, bytes | None]:
    """Every path under *root*, but the state `gh auth status` keeps for itself (main asks gh too)."""
    found: dict[str, bytes | None] = {}
    for dirpath, dirs, files in os.walk(root):
        if dirpath == str(root / "u" / ".local" / "state"):
            dirs[:] = [d for d in dirs if d != "gh"]
        found.update({os.path.join(dirpath, d): None for d in dirs})
        found.update({os.path.join(dirpath, f): Path(dirpath, f).read_bytes() for f in files})
    # The kernel keeps a copy of the last config.yaml that parsed on each read of a new content, as `main` does
    # (de2d6a1b93): the config's safety net, not doctor writing.
    return {path: data for path, data in found.items()
            if not re.search(r"/h/backups(/config(/config\.yaml\.good\.[0-9-]+)?)?$", path)}


def _doctor(root: Path, dotenv: str, *argv: str) -> subprocess.CompletedProcess[str]:
    home, user = root / "h", root / "u"
    home.mkdir()
    (user / ".local" / "state").mkdir(parents=True)
    (home / "config.yaml").write_text(CONFIG)
    (home / ".env").write_text(dotenv)
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON")) and "PROXY" not in k.upper()}
    env = {**keep, "HERMES_HOME": str(home), "HOME": str(user), "NO_COLOR": "1", "TERM": "dumb", "NO_PROXY": "*"}
    before = _tree(root)
    done = subprocess.run([str(NEW), "doctor", *argv], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120, check=False)
    assert _tree(root) == before, "doctor changed the home or the user's directory"
    return done


def test_sections_in_mains_order_and_probes_answer_what_the_endpoint_says(tmp_path: Path, endpoint: str) -> None:
    dotenv = (f"KIMI_API_KEY=good\nKIMI_BASE_URL={endpoint}\n"
              f"DEEPSEEK_API_KEY=stale\nDEEPSEEK_BASE_URL={endpoint}\n")
    done = _doctor(tmp_path, dotenv)
    lines = done.stdout.splitlines()
    assert [line[2:] for line in lines if line.startswith("◆ ")] == SECTIONS
    assert "  ✓ Kimi / Moonshot     " in lines
    assert "  ✗ DeepSeek             (invalid API key)" in lines
    numbered = [line for line in lines if line[:5].strip().rstrip(".").isdigit()]
    assert "Check DEEPSEEK_API_KEY in .env" in [line.split(". ", 1)[1] for line in numbered]
    assert done.returncode == 1


def test_forms_not_built_print_nothing(tmp_path: Path) -> None:
    done = _doctor(tmp_path, "", "--fix")
    assert (done.returncode, done.stdout) == (69, "")
    assert done.stderr.strip() == "`hermes doctor --fix` is not in this build of Hermes yet."
