"""Twenty platforms configured, three reachable: the real `hermes gateway run` from the default
profile of a root with two named profiles (one gateway serves all three, `main`'s multiplexer).
Seventeen platforms point at local ports nobody listens on (Telegram, Discord, Slack, Mattermost,
Matrix, Signal, SimpleX, BlueBubbles, IRC, email, ntfy; several twice, in another profile, with other
credentials); the loopback platform in each profile is the reachable three.
`tests/e2e/fake_provider.py` is the model.

What the user of such a setup observes, and what this checks:
- the gateway reaches its ready line at once (no platform is waited for);
- each reachable platform answers a message while the seventeen retry;
- the gateway's process uses little CPU while they retry (no hot loop) and answers promptly
  (the loop is not starved);
- the log says once per platform that it could not connect, not once per retry;
- `gateway_state.json` names each platform's state (`connected`, `retrying`) and why; `hermes
  gateway status` lists none of them as failed (`main` lists only the `fatal` ones).

Broken variants (`_refs/tmp/gateway-robust/broken/fleet-*.txt`): a supervisor that logs every
retry fails the log bound; one that never reports `retrying` fails the state check.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_fleet", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("posix")

UNREACHABLE = {
    "default": ("telegram", "discord", "slack", "mattermost", "matrix", "signal", "simplex", "bluebubbles", "irc", "email",
                "ntfy"),
    "work": ("telegram", "mattermost", "matrix", "signal", "simplex", "irc"),
    "home": (),
}


def _closed_port() -> int:
    """A local port nothing listens on (bound once, released): connecting is refused at once."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _env(root: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "NOTIFY_SOCKET", "WATCHDOG",
                                                                      "INVOCATION_ID"))}
    return env | {"HERMES_HOME": str(root), "HERMES_GATEWAY_LOCK_DIR": str(root.parent / "locks"), "TZ": "UTC",
                  "NO_COLOR": "1", "XDG_CONFIG_HOME": str(root.parent / "xdg"), "HOME": str(root.parent)}


def _configure(home: Path, name: str, model: int, dead: int) -> None:
    home.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{dead}"
    config = (f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{model}/v1\n"
              "loopback:\n  port: 0\n  home_channel: home\n")
    if "discord" in UNREACHABLE[name]:
        config += f"discord:\n  api_url: {url}/api\n"
    if "slack" in UNREACHABLE[name]:
        config += f"slack:\n  base_url: {url}/api\n"
    (home / "config.yaml").write_text(config)
    values = {
        "telegram": f"TELEGRAM_BOT_TOKEN=1{dead}:{name}\nTELEGRAM_BASE_URL={url}\n",
        "discord": f"DISCORD_BOT_TOKEN=discord-{name}\n",
        "slack": f"SLACK_BOT_TOKEN=xoxb-{name}\nSLACK_APP_TOKEN=xapp-{name}\n",
        "mattermost": f"MATTERMOST_TOKEN=mm-{name}\nMATTERMOST_URL={url}\n",
        "matrix": f"MATRIX_HOMESERVER={url}\nMATRIX_ACCESS_TOKEN=mx-{name}\n",
        "signal": f"SIGNAL_HTTP_URL={url}\nSIGNAL_ACCOUNT=+1555000{dead % 10000:04d}\n",
        "simplex": f"SIMPLEX_WS_URL=ws://127.0.0.1:{dead}\n",
        "bluebubbles": f"BLUEBUBBLES_SERVER_URL={url}\nBLUEBUBBLES_PASSWORD=pw-{name}\n",
        "irc": f"IRC_SERVER=127.0.0.1\nIRC_PORT={dead}\nIRC_USE_TLS=false\nIRC_NICKNAME=h{name}\nIRC_CHANNEL=#lab\n",
        "email": (f"EMAIL_ADDRESS=bot@{name}.test\nEMAIL_PASSWORD=pw\nEMAIL_IMAP_HOST=127.0.0.1\n"
                  f"EMAIL_IMAP_PORT={dead}\nEMAIL_SMTP_HOST=127.0.0.1\nEMAIL_SMTP_PORT={dead}\nEMAIL_POLL_INTERVAL=1\n"),
        "ntfy": f"NTFY_TOPIC=hermes-{name}\nNTFY_SERVER_URL={url}\n",
    }
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake\nLOOPBACK_ALLOW_ALL_USERS=true\n"
                               + "".join(values[p] for p in UNREACHABLE[name]))


class Chat:
    """The loopback platform's wire of one profile."""

    def __init__(self, home: Path, timeout: float = 30) -> None:
        record = home / "gateway" / "loopback.json"
        _until(record.exists, timeout)
        self.sock = socket.create_connection(("127.0.0.1", json.loads(record.read_text())["port"]))
        self.buffer = b""
        self.sends: list[str] = []

    def ask(self, text: str, message: str, timeout: float = 30) -> tuple[str, float]:
        began = time.monotonic()
        self.sock.sendall(json.dumps({"chat": "c1", "user": "u1", "id": message, "text": text}).encode() + b"\n")
        deadline = began + timeout
        while not self.sends:
            assert time.monotonic() < deadline, "no answer"
            self.sock.settimeout(max(0.01, deadline - time.monotonic()))
            self.buffer += self.sock.recv(65536)
            *lines, self.buffer = self.buffer.split(b"\n")
            self.sends += [f["text"] for f in map(json.loads, filter(None, lines)) if f["op"] == "send"]
        return self.sends.pop(0), time.monotonic() - began


def hermes(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([HERMES, *args], env=_env(root), capture_output=True, text=True, timeout=60)


def _until(check: Callable[[], bool], timeout: float = 20, why: Callable[[], object] = lambda: None) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, f"condition never held: {why()}"
        time.sleep(0.05)


def _cpu(pid: int) -> float:
    """Seconds of CPU the process has used (user + system)."""
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


@pytest.fixture
def fleet(tmp_path: Path) -> Iterator[tuple[Path, subprocess.Popen[str], float]]:
    server = fake_provider.serve([{"text": "answer one"}, {"text": "answer two"}, {"text": "answer three"}],
                                 tmp_path / "requests.jsonl")
    root = tmp_path / "hermes"
    dead = _closed_port()
    _configure(root, "default", server.server_address[1], dead)
    for name in ("work", "home"):
        assert hermes(root, "profile", "create", name).returncode == 0
        _configure(root / "profiles" / name, name, server.server_address[1], dead)
    began = time.monotonic()
    proc = subprocess.Popen([HERMES, "gateway", "run"], env=_env(root), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    log = root / "logs" / "gateway.log"
    try:
        _until(lambda: (log.exists() and "Press Ctrl+C to stop" in log.read_text()) or proc.poll() is not None, 60)
        assert proc.poll() is None, proc.communicate()
        yield root, proc, time.monotonic() - began
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=30)
        server.shutdown()
        server.server_close()


def _logs(root: Path) -> str:
    paths = [root / "logs" / "gateway.log", *(root / "profiles" / n / "logs" / "gateway.log" for n in ("work", "home"))]
    return "".join(p.read_text() for p in paths if p.exists())


def _states(root: Path) -> dict[str, Any]:
    return json.loads((root / "gateway_state.json").read_text())["platforms"]


def test_three_reachable_serve_while_seventeen_back_off(fleet) -> None:
    root, proc, ready_after = fleet
    assert ready_after < 30, ready_after
    assert sorted(json.loads((root / "gateway_state.json").read_text())["served_profiles"]) == \
        ["default", "home", "work"]
    expected = {(p if n == "default" else f"{n}:{p}") for n, ps in UNREACHABLE.items() for p in ps}
    assert len(expected) == 17
    _until(lambda: {k for k, v in _states(root).items() if v["state"] == "retrying"} == expected, 30,
           lambda: _states(root))
    states = _states(root)
    connected = sorted(k for k, v in states.items() if v["state"] == "connected")
    assert connected == ["home:loopback", "loopback", "work:loopback"], states
    assert all(states[k]["error_message"] for k in expected), states

    cpu_before, wall_before = _cpu(proc.pid), time.monotonic()
    for home, answer in ((root, "answer one"), (root / "profiles" / "work", "answer two"),
                         (root / "profiles" / "home", "answer three")):
        text, latency = Chat(home).ask("hello", "m1")
        assert text == answer
        assert latency < 10, latency
    time.sleep(max(0.0, 12 - (time.monotonic() - wall_before)))   # several backoff rounds (1, 2, 4, 8 s)
    cpu = _cpu(proc.pid) - cpu_before
    assert cpu < 0.5 * (time.monotonic() - wall_before), cpu   # retrying 17 platforms is not a hot loop

    logs = _logs(root)
    for platform in UNREACHABLE["default"]:
        lines = re.findall(rf"\b{platform} (?:could not connect|disconnected) \(", logs)
        assert len(lines) == sum(platform in ps for ps in UNREACHABLE.values()), (platform, lines)
    retries = len(re.findall(r"(could not connect|disconnected) \(", logs))
    assert retries == 17, retries   # one line per platform per change of state, not per retry

    status = hermes(root, "gateway", "status")
    assert status.stdout.startswith(f"✓ Gateway is running (PID: {proc.pid})"), status.stdout
    assert "⚠" not in status.stdout, status.stdout   # retrying is not a failure: `main` lists only fatal ones
