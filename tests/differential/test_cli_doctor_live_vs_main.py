"""`hermes doctor --live`, differential: the live section's rows and the issues it adds, through `main` and through
this build on generated homes.

No probe here reaches the internet: every keyed probe goes through a proxy on a closed local port, so each fails
with the connection error (the same `httpx` text on both sides). What is compared: which backends are probed,
skipped (and why) or warned about, in `main`'s order; an MCP server answering `initialize` + `tools/list` (the
test server), a malformed entry, a command that does not exist; the TTS/STT provider rows; the probe timeout
setting read as `main` reads it; a Chromium pinned to the build in `main`'s runtime store, launched and stopped.
"""

import re
import shutil
import sys
from pathlib import Path

import pytest
from cli_pair import run
from main_tree import CHECKOUT, environment, requires_main
from test_cli_status_vs_main import doctor_sections

pytestmark = requires_main

SERVER = Path(__file__).resolve().parents[1] / "integration" / "mcp_servers" / "server.py"
DEAD_PROXY = {"HTTPS_PROXY": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9"}
# Not a browser on either side, so neither launches one (the pin wins over any installed Chromium).
NO_BROWSER = "browser:\n  executable_path: /nonexistent/chromium\n"
MCP = (f"mcp_servers:\n  one:\n    command: {sys.executable}\n    args: [{SERVER}]\n  bad: 5\n"
       f"  zz-missing:\n    command: /nonexistent/mcp-server\n")
HOMES: dict[str, dict[str, str]] = {
    "nothing-configured": {"config.yaml": NO_BROWSER, ".env": ""},
    "keys-behind-dead-proxy": {"config.yaml": NO_BROWSER, ".env": "FIRECRAWL_API_KEY=fc-x\nFAL_KEY=fal-x\n"},
    "mcp-servers": {"config.yaml": NO_BROWSER + MCP, ".env": ""},
    "audio-rows": {"config.yaml": NO_BROWSER + "tts:\n  provider: openai\nstt:\n  provider: whisper-x\n",
                   ".env": ""},
    "audio-keyed": {"config.yaml": NO_BROWSER + "tts:\n  provider: ElevenLabs\nstt:\n  provider: groq\n",
                    ".env": "ELEVENLABS_API_KEY=el-x\nGROQ_API_KEY=gq-x\n"},
    "audio-local": {"config.yaml": NO_BROWSER + "tts:\n  provider: edge\nstt:\n  provider: local\n", ".env": ""},
    "odd-timeout": {"config.yaml": NO_BROWSER + "doctor:\n  live_probe_timeout: soon\n",
                    ".env": "FIRECRAWL_API_KEY=fc-x\n"},
}
TITLE = "Live Backend Probes (opt-in, real calls)"


def _chromium() -> str | None:
    """The Chromium in `main`'s runtime store, pinned on both sides so each launches the same build."""
    if CHECKOUT is None:
        return None
    runtime = Path(environment().get("HERMES_RUNTIME_DIR", "/nonexistent"))
    return next((str(p) for p in sorted(runtime.glob("chromium-*/chrome-linux64/chrome")) if p.is_file()), None)


CHROMIUM = _chromium()
if CHROMIUM is not None:
    HOMES["browser-launch"] = {"config.yaml": f"browser:\n  executable_path: {CHROMIUM}\n", ".env": ""}


def _live(out: str) -> tuple[list[str], list[str]]:
    rows = dict(doctor_sections(out)).get(TITLE)
    assert rows is not None, out[-2000:]
    issues = re.findall(r"^  \d+\. (Live probe failed: .*)$", out, re.M)
    return rows, issues


@pytest.mark.parametrize("name", list(HOMES))
def test_doctor_live_matches_main(name: str, tmp_path: Path) -> None:
    results = []
    for side in ("main", "new"):
        root = tmp_path / side
        (root / "h").mkdir(parents=True)
        (root / "bin").mkdir()
        for tool in ("realpath", "dirname"):
            (root / "bin" / tool).symlink_to(shutil.which(tool) or tool)
        for file, text in HOMES[name].items():
            (root / "h" / file).write_text(text)
        ran = run(side, ["doctor", "--live"], root, {"PATH": str(root / "bin"), **DEAD_PROXY}, timeout=300)
        assert ran.code in (0, 1), ran.err
        results.append(_live(ran.out))
    assert results[1] == results[0]
