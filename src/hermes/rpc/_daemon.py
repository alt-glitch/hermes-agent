"""The profile's WebSocket server as a background process: `ensure` starts it once and says where.

The server writes `<home>/rpc/endpoint.json` (owner-only: it holds the token) when it listens:
`{"process": ProcessId, "ws_url", "http_origin", "token"}`. `ensure` holds a lock beside that
file, reuses the recorded server when the process is provably the same one and answers its
health probe, and otherwise starts a new one, detached from the caller (the desktop app quits;
the server stays), then waits for its record.

Output of `python -m hermes.rpc ensure --json` (exit 0 either way):
`{"state": "ready", "endpoint": {"ws_url", "http_origin"}, "token"}` or
`{"state": "failed", "reason_code", "detail"}`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from hermes.core.fs import MISSING, FileLock, read_json, write_secret
from hermes.core.home import Home
from hermes.core.proc import ProcessId, Verdict, verdict

START_TIMEOUT = 30.0


def endpoint_path(home: Home) -> Path:
    return home.path / "rpc" / "endpoint.json"


def record(home: Home, ws_url: str, token: str) -> None:
    """Called by the server once it listens."""
    origin = "http://" + ws_url.removeprefix("ws://").split("/", 1)[0]
    path = endpoint_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_secret(path, json.dumps({"process": ProcessId.current().to_json(), "ws_url": ws_url,
                                   "http_origin": origin, "token": token}))


def ensure(home: Home) -> dict[str, Any]:
    path = endpoint_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock.beside(path, timeout=START_TIMEOUT + 5):
        current = _live(path)
        if current is not None:
            return _ready(current)
        child = _spawn(home)
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            current = _live(path, pid=child.pid)
            if current is not None:
                return _ready(current)
            if child.poll() is not None:
                return {"state": "failed", "reason_code": "exited",
                        "detail": f"the server exited with {child.returncode}; see {home.path / 'logs' / 'rpc.log'}"}
            time.sleep(0.05)
        return {"state": "failed", "reason_code": "timeout", "detail": f"no endpoint after {START_TIMEOUT:.0f} s"}


def _live(path: Path, pid: int | None = None) -> dict[str, Any] | None:
    raw = read_json(path)
    if raw is MISSING or not isinstance(raw, dict):
        return None
    try:
        process = ProcessId.parse(raw["process"])
    except (KeyError, ValueError, TypeError):
        return None
    if (pid is not None and process.pid != pid) or verdict(process) is not Verdict.SAME:
        return None
    import urllib.request  # only when a recorded server is probed

    try:
        with urllib.request.urlopen(f"{raw['http_origin']}/health", timeout=2) as response:
            return raw if response.status == 200 else None
    except OSError:
        return None


def _ready(raw: dict[str, Any]) -> dict[str, Any]:
    return {"state": "ready", "endpoint": {"ws_url": raw["ws_url"], "http_origin": raw["http_origin"]},
            "token": raw["token"]}


def _spawn(home: Home) -> subprocess.Popen[bytes]:
    logs = home.mkdir("logs")
    environ = {**os.environ, "HERMES_HOME": str(home.path)}
    argv = [sys.executable, "-m", "hermes.rpc", "--ws", "127.0.0.1:0", "--record"]
    with (logs / "rpc.log").open("ab") as log:
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=environ,
                                cwd=str(home.path), start_new_session=True,
                                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
