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

import errno
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core.endpoint import Endpoint
from hermes.core.fs import FileLock, write_secret
from hermes.core.home import Home, ProfileId, ProfileRetired
from hermes.core.proc import ProcessId, Verdict, verdict
from hermes.core.profiles.ownership import ProfileOwner, marker
from hermes.store import migrate

START_TIMEOUT = 30.0
EXIT_CODES = {"ready": 0, "starting": 5, "inaccessible": 7}
UPGRADING = ("Hermes is updating this profile's stored history for this version. It happens once; a large history "
             "can take a few minutes.")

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


@dataclass(frozen=True, slots=True)
class _Server:
    owner: ProfileOwner
    process: ProcessId
    ws_url: str
    http_origin: str
    socket: Endpoint
    token: str = field(repr=False)

    @classmethod
    def read(cls, owner: ProfileOwner) -> _Server:
        # This file is written atomically by record(). Never wait on a pipe or read a linked file.
        path = owner.path / "rpc" / "endpoint.json"
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("not a regular endpoint record")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(before, os.fstat(stream.fileno())):
                raise ValueError("endpoint record changed")
            data = stream.read(65537)
            raw = json.loads(data) if len(data) <= 65536 else None
        if not isinstance(raw, dict):
            raise ValueError("invalid endpoint record")
        ws = Endpoint.parse(raw["ws_url"])
        host = f"[{ws.host}]" if ":" in ws.host else ws.host
        authority = f"{host}:{ws.port}"
        # Local discovery uses a numeric loopback listener. Remote machines have their own
        # explicit connection settings. A profile selector or credentials cannot ride in the URL.
        if (not ws.is_loopback or ws.host == "localhost" or not ws.port
                or raw["ws_url"] not in (f"ws://{authority}/", f"ws://{authority}")
                or raw["http_origin"] != f"http://{authority}"):
            raise ValueError("invalid local server address")
        token = raw["token"]
        if not isinstance(token, str) or not token.isascii() or not token.isprintable() or not token.strip():
            raise ValueError("invalid local server credential")
        return cls(owner, ProcessId.parse(raw["process"]), raw["ws_url"], raw["http_origin"], ws, token)

    def current(self) -> bool:
        try:
            self.owner.check()
            return verdict(self.process) is Verdict.SAME and self == self.read(self.owner)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return False

    def ready(self) -> dict[str, Any]:
        return {"state": "ready", "reason_code": None,
                "endpoint": {"ws_url": self.ws_url, "http_origin": self.http_origin}}

    def get(self, *, ticket: bool) -> bytes:
        # Connect directly to the recorded socket. A system proxy or redirect must never
        # receive the profile credential. Health needs no credential.
        from http.client import HTTPConnection, HTTPException

        conn = HTTPConnection(self.socket.host, self.socket.port, timeout=5 if ticket else 2)
        try:
            conn.request("GET", "/api/ticket" if ticket else "/health",
                         headers={"Authorization": f"Bearer {self.token}"} if ticket else {})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ValueError("local gateway refused request")
                data = response.read(4097) if ticket else b""
                if len(data) > 4096:
                    raise ValueError("oversized gateway response")
                return data
        except HTTPException as exc:
            raise ValueError("invalid gateway response") from exc
        finally:
            conn.close()


def ensure(home: Home, timeout: float = START_TIMEOUT) -> dict[str, Any]:
    """The verdict `gateway ensure` prints (no credential)."""
    result = _ensure(home, timeout, start=True)
    return result.ready() if isinstance(result, _Server) else result


def attach(home: Home, *, start: bool, timeout: float = START_TIMEOUT) -> dict[str, Any]:
    """The verdict plus a fresh single-use ticket; without *start*, only a running server is used."""
    server = _ensure(home, timeout, start=start)
    if not isinstance(server, _Server):
        if server.get("reason_code") == "profile_runs_elsewhere":
            # The CLI detail includes a recovery path. Desktop gets a short owner label.
            owner = marker(home)
            plugin = owner.plugin() if owner else None
            server.update(profile=home.profile.name, plugin=plugin if plugin and len(plugin) <= 80 else None)
        return server
    try:
        result = json.loads(server.get(ticket=True))
        ticket = result.get("ticket") if isinstance(result, dict) else None
        if (not isinstance(ticket, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", ticket)
                or ticket == server.token):
            raise ValueError("invalid ticket")
    except (OSError, ValueError, RecursionError):
        return _failed("inaccessible", "ticket", "The local gateway did not issue a valid ticket.")
    if not server.current():
        return _changed()
    from hermes.rpc.transport.websocket import SUBPROTOCOL, TOKEN_PREFIX

    return server.ready() | {"url": server.ws_url, "protocols": [SUBPROTOCOL, TOKEN_PREFIX + ticket], "ticket": ticket}


def _changed() -> dict[str, Any]:
    return _failed("inaccessible", "owner_changed", "The gateway changed during connection. Try again.")


def _disk_full() -> dict[str, Any]:
    return _failed("inaccessible", "disk_full", "The profile disk is full. Free some space and retry.")


def _ensure(home: Home, timeout: float, *, start: bool) -> _Server | dict[str, Any]:
    """The live record (with its token), or a failed verdict."""
    try:
        return _locate(home, timeout, start=start)
    except OSError as error:
        if errno.errorcode.get(error.errno) in {"ENOSPC", "EDQUOT"}:
            return _disk_full()
        raise


def _locate(home: Home, timeout: float, *, start: bool) -> _Server | dict[str, Any]:
    if owner := marker(home):
        return _failed("inaccessible", "profile_runs_elsewhere", owner.message()[:500])
    try:
        path = _prepare_endpoint(home)
    except ProfileRetired:
        return _failed("inaccessible", "absent", f"profile {home.profile.name!r} no longer exists at {home.path}")
    profile = ProfileOwner.bind(home.path)
    with FileLock.beside(path, timeout=timeout + 5):
        if owner := marker(home):
            return _failed("inaccessible", "profile_runs_elsewhere", owner.message()[:500])
        current = _live(profile)
        if current is not None:
            return current
        if not start:
            return _failed("inaccessible", "absent", "no server runs for this profile; pass --start")
        if profile.problem():
            return _changed()
        child = spawn(home)
        deadline = time.monotonic() + timeout
        upgraded = False  # seen at any point of the wait: the build can end seconds before the endpoint appears
        while time.monotonic() < deadline:
            if owner := marker(home):
                return _failed("inaccessible", "profile_runs_elsewhere", owner.message()[:500])
            # A starter may hand off to a running host before that host publishes
            # this new profile's endpoint. Its process and health still need proof.
            code = child.poll()
            current = _live(profile, pid=child.pid if code is None else None)
            if current is not None:
                return current
            if code is not None and code != 0:
                # A full disk can prevent the child from reporting even its own
                # error. Never send a private or stale log tail to an attaching client.
                try:
                    if shutil.disk_usage(home.path).free == 0:
                        return _disk_full()
                except OSError:
                    pass
                return _failed("inaccessible", "exited",
                               f"the server exited with {child.returncode}; see {home.path / 'logs' / 'rpc.log'}")
            upgraded = upgraded or _upgrading(home)
            time.sleep(0.05)
        if upgraded or _upgrading(home):
            return _failed("starting", "upgrading", UPGRADING)
        return _failed("starting", "deadline", f"no endpoint after {timeout:.0f} s")


def _upgrading(home: Home) -> bool:
    """Whether a store of a profile the gateway serves is being upgraded: the gateway opens them before it
    publishes its endpoint, and the first start after an update can rebuild a large history's indexes for
    minutes. A client told so waits and asks again instead of reporting a failed start."""
    profiles = home.store.profiles_dir
    served = [path for path in profiles.iterdir() if path.is_dir()] if profiles.is_dir() else []
    return any(migrate.running(path) for path in {home.path, home.store.home(ProfileId.DEFAULT).path, *served})


def _live(owner: ProfileOwner, pid: int | None = None) -> _Server | dict[str, Any] | None:
    if owner.problem():
        return _changed()
    try:
        server = _Server.read(owner)
    except FileNotFoundError:
        return None
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        return _failed("inaccessible", "endpoint", "The local gateway record cannot be read. Restart the gateway.")
    if (pid is not None and server.process.pid != pid) or verdict(server.process) is not Verdict.SAME:
        return None
    try:
        server.get(ticket=False)
    except (OSError, ValueError):
        return None
    if not server.current():
        return _changed()
    return server


def _failed(state: str, reason: str, detail: str) -> dict[str, Any]:
    return {"state": state, "reason_code": reason, "detail": detail, "endpoint": None}


def spawn(home: Home) -> subprocess.Popen[bytes]:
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
