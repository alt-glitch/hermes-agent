"""A gateway world for a platform's integration test: `tests/e2e/fake_provider.py` as the model,
the real `hermes gateway run` process with a fresh home, its config and `.env`, and the helpers
every platform test needs (wait for a log line, read what the model was handed).
"""

import importlib.util
import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
HERMES = str(Path(sys.executable).parent / "hermes")
_spec = importlib.util.spec_from_file_location("fake_provider_world", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@dataclass
class World:
    """Started gateways and what to stop when the test ends."""

    root: Path
    procs: list[subprocess.Popen[bytes]] = field(default_factory=list)
    closers: list[Callable[[], None]] = field(default_factory=list)

    def gateway(self, steps: list[dict[str, Any]], *, config: str, env: dict[str, str], name: str = "home",
                strip: tuple[str, ...] = ()) -> tuple[Path, Path]:
        """Start a gateway whose model answers *steps*; *config* is YAML appended after the model
        block, *env* goes into the profile's `.env`. Returns (home, the model's request log)."""
        home, log = self.root / name, self.root / f"{name}-requests.jsonl"
        home.mkdir()
        server = fake_provider.serve(steps, log)
        self.closers.extend((server.server_close, server.shutdown))
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n{config}")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake\n" + "".join(f"{k}={v}\n" for k, v in env.items()))
        environ = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", *strip))}
        environ |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(self.root / "locks"), "TZ": "UTC"}
        self.procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=environ, cwd=home,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return home, log

    def close(self) -> None:
        for proc in self.procs:
            proc.terminate()
            proc.wait(timeout=20)
        for close in reversed(self.closers):
            close()


def log_says(home: Path, text: str, timeout: float = 30) -> str:
    """Wait until the gateway's log holds *text*; the whole log."""
    log = home / "logs" / "gateway.log"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if log.exists() and text in (content := log.read_text()):
            return content
        time.sleep(0.05)
    raise AssertionError(f"{text!r} never logged:\n" + (log.read_text() if log.exists() else ""))


def platform_state(home: Path, platform: str) -> str:
    return json.loads((home / "gateway_state.json").read_text())["platforms"][platform]["state"]


def user_texts(log: Path) -> list[str]:
    """What the model was handed as the user's turn, one per main-agent request, oldest first (without the
    first-contact note)."""
    if not log.exists():
        return []
    found: list[str] = []
    for line in log.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        body = row.get("body", row)
        if not body.get("tools"):
            continue
        users = [m for m in body.get("messages", []) if m.get("role") == "user"]
        content = users[-1]["content"] if users else ""
        text = content if isinstance(content, str) else " ".join(p.get("text", "") for p in content)
        found.append(fake_provider.words(text))
    return found
