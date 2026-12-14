"""A profile upgraded from `main` with Google Meet enabled keeps it without a command: the first start prepares the
port's pin (S6), through the real `hermes`, pm, uv and a package index on loopback.

`main` shipped google_meet in core and later as a plugin whose `playwright` it built into its own environment at
`hermes update`; the user never ran a step for it. The profile here is the one an upgrade leaves: `plugins.enabled`
names main's core-era key `google_meet`, nothing of the port's pins is prepared. Before any start the plugin is
listed as not loaded with the reason, and `hermes meet` says what it needs. The next `hermes -z` prepares the pin
before its turn and the model calls `meet_status` in that same run; `hermes meet status` answers afterwards. The
index serves a stand-in `playwright` 1.64.0 (the real one is a 40 MB download; the bot is not started here).
"""

import hashlib
import json
import subprocess
import threading
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.e2e.test_plugins_requirements import run, wheel

pytestmark = pytest.mark.platforms("linux")


@pytest.fixture
def index(tmp_path: Path) -> Iterator[str]:
    root = tmp_path / "index"
    filename, data = wheel("playwright", "1.64.0", "playwright")
    (root / "files").mkdir(parents=True)
    (root / "files" / filename).write_bytes(data)
    (root / "simple" / "playwright").mkdir(parents=True)
    (root / "simple" / "playwright" / "index.html").write_text(
        f'<a href="../../files/{filename}#sha256={hashlib.sha256(data).hexdigest()}">{filename}</a>\n')
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/simple"
    server.shutdown()
    server.server_close()
    thread.join()


def oneshot(home: Path, index: str, log: Path, steps: list[dict]) -> tuple[subprocess.CompletedProcess[str], list]:
    server = fake_provider.serve(steps, log)
    config = home / "config.yaml"
    kept = config.read_text()
    try:
        config.write_text(kept + f"model:\n  provider: custom\n  default: fake-model\n"
                                 f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        done = run(home, index, "-z", "Am I in a meeting?")
    finally:
        server.shutdown()
        server.server_close()
        config.write_text(kept)
    return done, [json.loads(line)["body"] for line in log.read_text().splitlines() if line] if log.exists() else []


def test_an_upgraded_profile_gets_google_meets_packages_at_its_first_start(tmp_path: Path, index: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("plugins:\n  enabled:\n  - google_meet\n")   # main's core-era key

    listed = json.loads(run(home, index, "plugins", "list", "--json").stdout)
    row = next(r for r in listed if r["name"] == "google-meet")
    assert row["status"] == "enabled" and row["source"] == "port shipped with Hermes"
    assert row["description"] == ("not loaded: needs playwright==1.64.0. Run `hermes plugins enable google-meet` "
                                  "to prepare them.")
    before = run(home, index, "meet", "status")
    assert before.returncode != 0
    assert "needs playwright==1.64.0" in before.stdout + before.stderr

    steps = [{"tool_calls": [{"name": "meet_status", "arguments": {}}]}, {"text": "No meeting."}]
    started, bodies = oneshot(home, index, tmp_path / "requests.jsonl", steps)
    assert started.returncode == 0, started.stdout + started.stderr
    assert "Preparing google-meet's Python packages (playwright==1.64.0)…\n✓ google-meet's Python packages are " \
           "ready.\n" in started.stderr
    answer = json.loads(next(m for m in bodies[-1]["messages"] if m["role"] == "tool")["content"])
    assert answer["ok"] is False   # the port answered in that same run: no meeting is active

    after = run(home, index, "meet", "status")   # main's answer with no meeting (exit 1, as main's)
    assert json.loads(after.stdout) == {"ok": False, "reason": "no active meeting"}, after.stdout + after.stderr
