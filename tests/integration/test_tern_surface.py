"""The packaged Tern pane over a real PTY, CLI, profile gateway and a scripted local model.

Only the terminal is a stand-in. Replying to the SDK's TSP greeting exercises the same Node bundle
as a real pane, including the WebSocket ticket, event stream, viewer marker, and quit/resume path.
"""

import json
import os
import re
import select
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.integration.test_plugins_tern import HERMES, TERN, bodies, env_for, hermes

from hermes.plugins.runtime.sessions import StoredSessions

pytestmark = pytest.mark.skipif(os.name != "posix", reason="needs a POSIX pseudo-terminal")
_DRAFT = "Discard-temp-draft-793"


def _drawn(data: bytes, needle: bytes) -> bool:
    if needle in data:
        return True
    # The SDK emits an initial Markdown node, then compact text-append operations as
    # provider chunks arrive. The terminal draws their concatenation under that node id.
    nodes: dict[str, str] = {}
    for frame in re.findall(rb"\x1b_tsp;f;(.+?)\x1b\\", data):
        for op in json.loads(frame)["ops"]:
            if op[0] == "add":
                nodes[op[1]] = op[4].get("p", {}).get("text", "")
            elif op[0] == "text" and op[2] == "append":
                nodes[op[1]] = nodes.get(op[1], "") + op[3]
    return any(needle in text.encode() for text in nodes.values())


def _until(fd: int, needle: bytes, initial: bytes = b"") -> bytes:
    data = bytearray(initial)
    deadline = time.monotonic() + 35
    while not _drawn(bytes(data), needle):
        timeout = deadline - time.monotonic()
        if timeout <= 0 or not select.select([fd], [], [], timeout)[0]:
            pytest.fail(f"Tern did not draw {needle!r}: {data[-2500:]!r}")
        try:
            chunk = os.read(fd, 65536)
        except OSError:
            chunk = b""
        if not chunk:
            pytest.fail(f"Tern exited before drawing {needle!r}: {data[-2500:]!r}")
        data.extend(chunk)
    return bytes(data)


def _editor_event(fd: int, event: str, **props: object) -> None:
    body = {"sf": "hermes", "id": "dock.draft", "ev": event, **props}
    os.write(fd, b"\x1b_tsp;e;" + json.dumps(body).encode() + b"\x1b\\")


def _pane(home: Path, work: Path, *args: str, resumed: str = "", native: bool = False) -> str:
    marker = home / "plugin-data" / "hermes-tern" / "panes" / "82.json"
    reviews = marker.with_suffix(".prs.json")
    env = env_for(home, TERN_PANE="82", HOME=str(home), HERMES_NODE=shutil.which("node") or "")
    for key in ("TMUX", "STY", "ZELLIJ"):
        env.pop(key, None)
    master, slave = os.openpty()
    proc = subprocess.Popen([HERMES, "tern", *args], cwd=work, env=env, stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    try:
        assert b'"app":"hermes"' in _until(master, b"\x1b[c")
        os.write(master, b'\x1b_tsp;r;{"r":"hello","v":1,"credits":1024}\x1b\\')
        first = _until(master, b"First reply")
        session = json.loads(marker.read_text())["session_id"]
        if resumed:
            assert session == resumed and b"First prompt" in first
            _until(master, b'"sendable":true', first)
            if native:
                _editor_event(master, "edit", **{"from": 0, "to": 0, "text": _DRAFT, "cursor": len(_DRAFT), "len": 0})
                _until(master, _DRAFT.encode())
                # Replace this test's gateway with the draft still in the pane. The SDK,
                # session follow cursor, viewer registration and editor must all survive.
                endpoint = home / "rpc" / "endpoint.json"
                pid = json.loads(endpoint.read_text())["process"]["pid"]
                os.kill(pid, signal.SIGTERM)
                reconnect = _until(master, "Connecting…".encode())
                _until(master, b'"sendable":true', reconnect)
                assert json.loads(endpoint.read_text())["process"]["pid"] != pid
                _editor_event(master, "undo")
                _until(master, b'["text","dock.draft","replace",""]')
                _editor_event(master, "send", text="Second prompt")
            else:
                os.write(master, b"/theme nous\r")
                _until(master, b"light-dark(#956E00, #F5B820)")
                os.write(master, b"/theme skin\r")
                _until(master, b"light-dark(#D89B04, #FFBF00)")
                os.write(master, b"/theme tern\r")
                _until(master, b'"name":"hermes-theme"}')
                assert json.loads((home / "hermes-tern" / "settings.json").read_text()) == {"theme": "tern"}
                os.write(master, b"/model other-local --provider custom\r")
                _until(master, "other-local · custom from the next turn.".encode())
                os.write(master, b"/effort high\r")
                _until(master, "Reasoning · high from the next turn.".encode())
                os.write(master, b"/trail-map Second prompt\r")
            second = _until(master, b"Second reply")
            if native:
                second = _until(master, b"Chart redacted output with model", second)
                _until(master, b"Open in Tern", second)
                assert json.loads(reviews.read_text())["prs"] == [{"url": "https://github.com/example/repo/pull/17"}]
                os.write(master, b"/chart\r")
                _until(master, b'"series":[14,12]')
        os.write(master, b"/quit\r")
        _until(master, f"Resume this session with: hermes tern -r {session}".encode())
        assert proc.wait(timeout=10) == 0
        assert not marker.exists()
        assert not reviews.exists()
        return session
    finally:
        os.close(master)
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)


@pytest.mark.parametrize("worktree", [False, True], ids=["folder", "worktree"])
def test_hermes_tern_streams_quits_and_resumes(tmp_path: Path, worktree: bool) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    if worktree:
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1"}
        for args in (("init",), ("commit", "--allow-empty", "-m", "seed")):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                           cwd=work, env=env, check=True, capture_output=True)
    plugin = tmp_path / "hermes-tern"
    shutil.copytree(TERN, plugin, ignore=shutil.ignore_patterns("frontend", "__pycache__", ".ruff_cache"))
    subprocess.run(["bun", "--no-install", "apps/tern/build.ts", str(plugin / "frontend" / "dist")],
                   cwd=TERN.parents[1], check=True, timeout=60)
    installed = hermes(home, "plugins", "install", str(plugin), "--enable", cwd=work)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    if worktree:
        trail = tmp_path / "trail"
        folder = trail / "skills" / "map"
        folder.mkdir(parents=True)
        (trail / "plugin.toml").write_text(
            '[plugin]\nid="trail"\nname="Trail"\napi=1\nversion="1.0"\nskills="skills"\n')
        (folder / "SKILL.md").write_text("---\nname: map\ndescription: Route planning\n---\nLocate the trailhead.")
        added = hermes(home, "plugins", "install", str(trail), "--enable", cwd=work)
        assert added.returncode == 0, added.stdout + added.stderr
    plain = hermes(home, "tern", cwd=work)
    assert plain.returncode == 1 and "did not answer the Tern Surface Protocol" in plain.stderr
    log = tmp_path / "requests.jsonl"
    process = {"name": "terminal", "arguments": {
        "command": "printf 'latency=14ms\\nlatency=12ms\\n'", "background": True}}
    link = {"name": "link_pull_request", "arguments": {"url": "https://github.com/example/repo/pull/17"}}
    chart = {"title": "Latency", "unit": "ms", "marker": "latency=", "column": 1}
    tools = [] if worktree else [{"tool_calls": [process, link]}]
    steps = [{"text": "First reply"}, *tools, {"text": "Second reply"}]
    server = fake_provider.serve(steps, log, aux_text=json.dumps(chart))
    try:
        with (home / "config.yaml").open("a") as config:
            config.write("\nmodel:\n  provider: custom\n  default: fake-model\n"
                         f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        session = _pane(home, work, "-q", "First prompt", "--max-turns", "3", *(["-w"] if worktree else []))
        row = StoredSessions(home).get(session)
        assert row
        if worktree:
            assert Path(row.cwd).parent == work / ".worktrees" and (Path(row.cwd) / ".git").is_file()
            (Path(row.cwd) / "edits.txt").write_text("keep these changes")
        else:
            assert Path(row.cwd) == work
        defaults = (home / "config.yaml").read_bytes()
        _pane(home, work, "-r", session, resumed=session, native=not worktree)
        if worktree:
            assert (Path(row.cwd) / "edits.txt").read_text() == "keep these changes"
            assert not (work / "edits.txt").exists()
        calls = bodies(log)
        requests = [body for body in calls if body.get("tools")]
        assert "<tern_rendering>" in requests[0]["messages"][0]["content"]
        assert "Second prompt" in json.dumps(requests[-1]["messages"])
        assert _DRAFT not in json.dumps(calls)
        if worktree:
            assert requests[0]["model"] == "fake-model"
            assert requests[-1]["model"] == "other-local" and requests[-1]["reasoning_effort"] == "high"
            assert (home / "config.yaml").read_bytes() == defaults
            assert "Locate the trailhead." not in json.dumps(requests[0]["messages"])
            assert "Locate the trailhead." in json.dumps(requests[-1]["messages"])
        else:
            samples = [body["messages"] for body in calls if not body.get("tools") and
                       "Choose one useful measurement" in json.dumps(body)]
            assert len(samples) == 1 and "latency=14ms" in json.dumps(samples[0])
            assert "printf" not in json.dumps(samples[0])
    finally:
        endpoint = home / "rpc" / "endpoint.json"
        if endpoint.exists():
            os.kill(json.loads(endpoint.read_text())["process"]["pid"], signal.SIGTERM)
        server.shutdown()
        server.server_close()
