"""The profile's WebSocket server as a background process: `ensure` starts it once and says where;
`attach` also hands the caller one single-use ticket to dial it.

The server writes `<home>/rpc/endpoint.json` (owner-only: it holds the server's own token) when it
listens: `{"process": ProcessId, "ws_url", "http_origin", "token"}`. `ensure` holds a lock beside
that file, reuses the recorded server when the process is provably the same one and answers its
health probe, and otherwise starts a new one, detached from the caller (the desktop app quits; the
server stays), then waits for its record.

What `hermes gateway ensure --json` prints is credential-free, as its help says (`main` too):
`{"state": "ready", "reason_code": null, "endpoint": {"ws_url", "http_origin"}}`, exit 0; or
`{"state": "starting" | "inaccessible", "reason_code", "detail", "endpoint": null}`, exit 5 (deadline)
or 7. `hermes gateway attach --start --json` prints the same verdict plus `url`, `protocols` (the
subprotocols to offer, the ticket in the second) and `ticket`: one credential, valid for one
handshake within 30 s, minted by the server for the holder of its token (`GET /api/ticket`).
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from hermes.core.fs import MISSING, FileLock, read_json, write_secret
from hermes.core.home import Home, ProfileRetired
from hermes.core.proc import ProcessId, Verdict, verdict
from hermes.core.profiles.ownership import marker

START_TIMEOUT = 30.0
EXIT_CODES = {"ready": 0, "starting": 5, "inaccessible": 7}

# An attach can start the shared gateway. Choices for one client travel with NewSession,
# including tool consent. They must not change the gateway's other chats or scheduled jobs.
_CLIENT_LAUNCH_ENV = frozenset({
    "HERMES_MODEL", "HERMES_INFERENCE_MODEL", "HERMES_INFERENCE_PROVIDER", "HERMES_CWD", "TERMINAL_CWD",
    "HERMES_YOLO", "HERMES_YOLO_MODE", "HERMES_ACCEPT_HOOKS", "HERMES_IGNORE_RULES", "HERMES_KANBAN_BOARD",
    "HERMES_TUI_PROVIDER", "HERMES_TUI_TOOLSETS", "HERMES_TUI_SKILLS", "HERMES_TUI_MAX_TURNS",
    "HERMES_TUI_CHECKPOINTS", "HERMES_TUI_PASS_SESSION_ID", "HERMES_TUI_CLIENT_ENV",
    "HERMES_TUI_IGNORE_RULES", "HERMES_TUI_ACCEPT_HOOKS", "HERMES_TUI_YOLO", "HERMES_TUI_RESUME",
    "HERMES_TUI_RESUME_CWD", "HERMES_TUI_ACTIVE_SESSION_FILE", "HERMES_TUI_OWNER_PID",
    "HERMES_TUI_RESUME_ARGV", "HERMES_TUI_RESUME_SESSION_ONLY", "OSC7577_TOKEN",
})


def _prepare_endpoint(home: Home) -> Path:
    """Neither a reconnecting client nor a late server may recreate a retired profile."""
    return home.mkdir("rpc") / "endpoint.json"


def record(home: Home, ws_url: str, token: str) -> None:
    """Called by the server once it listens."""
    origin = "http://" + ws_url.removeprefix("ws://").split("/", 1)[0]
    path = _prepare_endpoint(home)
    write_secret(path, json.dumps({"process": ProcessId.current().to_json(), "ws_url": ws_url,
                                   "http_origin": origin, "token": token}))


def ensure(home: Home, timeout: float = START_TIMEOUT) -> dict[str, Any]:
    """The verdict `gateway ensure` prints (no credential)."""
    raw = _ensure(home, timeout, start=True)
    return raw if "process" not in raw else _ready(raw)


def attach(home: Home, *, start: bool, timeout: float = START_TIMEOUT) -> dict[str, Any]:
    """The verdict plus a fresh single-use ticket; without *start*, only a running server is used."""
    raw = _ensure(home, timeout, start=start)
    if raw.get("reason_code") == "profile_runs_elsewhere":
        # The CLI detail includes a recovery path. Give Desktop a short owner
        # label instead. A handoff during the lookup still requires a retry.
        owner = marker(home)
        plugin = owner.plugin() if owner else None
        return raw | {"profile": home.profile.name, "plugin": plugin if plugin and len(plugin) <= 80 else None}
    if "process" not in raw:
        return raw
    import urllib.request  # only when a server is asked for a ticket

    try:
        request = urllib.request.Request(f"{raw['http_origin']}/api/ticket",
                                         headers={"Authorization": f"Bearer {raw['token']}"})
        with urllib.request.urlopen(request, timeout=5) as response:
            ticket = json.loads(response.read())["ticket"]
    except (OSError, ValueError, KeyError) as error:
        return _failed("inaccessible", "ticket", f"the server gave no ticket: {error}")
    from hermes.rpc.transport.websocket import SUBPROTOCOL, TOKEN_PREFIX

    return _ready(raw) | {"url": raw["ws_url"], "protocols": [SUBPROTOCOL, TOKEN_PREFIX + ticket], "ticket": ticket}


def _ensure(home: Home, timeout: float, *, start: bool) -> dict[str, Any]:
    """The live record (with its token), or a failed verdict."""
    if owner := marker(home):
        return _failed("inaccessible", "profile_runs_elsewhere", owner.message()[:500])
    try:
        path = _prepare_endpoint(home)
    except ProfileRetired:
        return _failed("inaccessible", "absent", f"profile {home.profile.name!r} no longer exists at {home.path}")
    with FileLock.beside(path, timeout=timeout + 5):
        if owner := marker(home):
            return _failed("inaccessible", "profile_runs_elsewhere", owner.message()[:500])
        current = _live(path)
        if current is not None:
            return current
        if not start:
            return _failed("inaccessible", "absent", "no server runs for this profile; pass --start")
        child = _spawn(home)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if owner := marker(home):
                return _failed("inaccessible", "profile_runs_elsewhere", owner.message()[:500])
            # A starter may hand off to a running host before that host publishes
            # this new profile's endpoint. Its process and health still need proof.
            code = child.poll()
            current = _live(path, pid=child.pid if code is None else None)
            if current is not None:
                return current
            if code is not None and code != 0:
                return _failed("inaccessible", "exited",
                               f"the server exited with {child.returncode}; see {home.path / 'logs' / 'rpc.log'}")
            time.sleep(0.05)
        return _failed("starting", "deadline", f"no endpoint after {timeout:.0f} s")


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
    return {"state": "ready", "reason_code": None,
            "endpoint": {"ws_url": raw["ws_url"], "http_origin": raw["http_origin"]}}


def _failed(state: str, reason: str, detail: str) -> dict[str, Any]:
    return {"state": state, "reason_code": reason, "detail": detail, "endpoint": None}


def _spawn(home: Home) -> subprocess.Popen[bytes]:
    logs = home.mkdir("logs")
    environ = {key: value for key, value in os.environ.items() if key not in _CLIENT_LAUNCH_ENV}
    environ["HERMES_HOME"] = str(home.path)
    # The gateway that serves this profile: it serves this WebSocket beside the messaging
    # platforms, so the desktop and a chat platform share one process, one busy owner and one
    # queue per session. For a named profile that is the root's gateway, serving every profile.
    # The caller already resolved the requested profile. In particular an explicit default
    # must not follow the terminal's sticky active_profile again in the child.
    argv = [sys.executable, "-m", "hermes.gateway", "--ensure", f"--profile={home.profile.name}"]
    with (logs / "rpc.log").open("ab") as log:
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=environ,
                                cwd=str(home.path), start_new_session=True,
                                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
