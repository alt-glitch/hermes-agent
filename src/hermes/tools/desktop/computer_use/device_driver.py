"""cua-driver on the user's own computer (`computer_use` with `device="user"`), through the Hermes Desktop app.

The user's computer is reached only through `device.exec` (one shell script per exec), so the driver is spoken to
over its CLI, not MCP stdio (`main`'s `tools/computer_use/cua_backend_device.py`, the same scripts):

* `start`: a private `cua-driver serve` daemon on a private socket or named pipe (reused while it answers
  `status`), under a watchdog that stops it once no call touched its heartbeat for 10 minutes; then `tools/list`,
  read once by piping the MCP handshake through `cua-driver mcp --socket` in one exec.
* `call`: `cua-driver call <tool> <json> --socket <sock>`; its JSON is the tool's structured result. A screenshot
  is written to a file there and copied back in chunks under the app's output cap (`fetch`), never printed inline.

Session state (the `start_session` identity, element tokens) lives in that daemon, so it holds across calls as
with the local MCP transport. `Cua` above it is the same for both transports.
"""

import base64
import binascii
import contextlib
import json
import shlex
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Protocol

from hermes.core.json import JsonObject, JsonValue
from hermes.core.units import Seconds, seconds
from hermes.model import Cancel
from hermes.tools.device.backend import DeviceBackend
from hermes.tools.exec import shell
from hermes.tools.exec.environment import Environment

DRIVER = "cua-driver"
SHOT_MAX_BYTES = 32 * 1024 * 1024
FETCH_CHUNK_BYTES = 512 * 1024   # the app keeps about the last 1 MiB of an exec's output; base64 of this fits
_START_TIMEOUT_S = seconds(60)
_CALL_TIMEOUT_S = seconds(30)
_SOCKET_DIR_MAX = 80             # a Unix socket path is capped near 104 bytes: a deep temp dir falls back to /tmp
_IDLE_EXIT_MIN = 10              # a daemon no call touched for this long stops itself
_SHOT_TOOLS = frozenset({"get_window_state", "get_desktop_state"})
_MCP_LIST_TOOLS = "\n".join(json.dumps(m) for m in (
    {"jsonrpc": "2.0", "id": 1, "method": "initialize",
     "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "hermes", "version": "1"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})) + "\n"


@dataclass(frozen=True, slots=True)
class Ran:
    code: int
    output: str


class Shell(Protocol):
    """The user's computer's shell, as one tool call reaches it (its grant, its Stop)."""

    def run(self, script: str, *, timeout: Seconds, stdin: str | None = None) -> Ran: ...

    def can_run_unasked(self) -> bool:
        """Whether a script would run now without asking the person (a grant is held)."""
        ...


class DeviceShell:
    """The user's computer through the Desktop's `device.exec`, as one `device="user"` call reaches it: its grant
    (the backend carries it on this thread), its Stop, and the terminal's device environment there."""

    def __init__(self, env: Environment, backend: DeviceBackend, cancel: Cancel) -> None:
        self._env, self._backend, self._cancel = env, backend, cancel
        self._cwd = backend.route.device.temp_dir or "/tmp"

    def run(self, script: str, *, timeout: Seconds, stdin: str | None = None) -> Ran:
        """*script* as the terminal runs a command there (`main`'s `execute(cwd=temp_dir)`): in the user's login
        environment (the device slot's snapshot) and their computer's temp dir, not where the app starts commands."""
        marker = shell.new_marker()
        with self._env.lock:
            wrapped = shell.foreground(script, self._cwd, marker, self._env.snapshot, save=False)
            done = self._backend.run(wrapped, cwd=self._cwd, timeout=timeout, stop=lambda: self._cancel.is_set,
                                     stdin=None if stdin is None else stdin.encode())
        _, output = shell.split_marker((done.output + done.stderr).decode("utf-8", "replace"), marker)
        return Ran(done.returncode, output)

    def can_run_unasked(self) -> bool:
        route = self._backend.route
        return route.grants.standing() is not None and route.connected()


class FetchError(RuntimeError):
    pass


def fetch(shell: Shell, path: str, max_bytes: int) -> bytes:
    """The file at *path* on the user's computer, in chunks (`main`'s `DeviceEnvironment.fetch_file`)."""
    quoted = shlex.quote(path)
    sized = shell.run(f"[ -f {quoted} ] && wc -c < {quoted}", timeout=seconds(30))
    tail = sized.output.strip().splitlines()[-1:] or [""]
    if sized.code != 0 or not tail[0].strip().isdigit():
        raise FetchError(f"could not read {path!r} on the user's computer")
    size = int(tail[0].strip())
    if size > max_bytes:
        raise FetchError(f"{path!r} exceeds the {max_bytes // (1024 * 1024)} MB delivery limit")
    data = bytearray()
    for offset in range(0, size, FETCH_CHUNK_BYTES):
        marker = f"__HERMES_FETCH_{uuid.uuid4().hex[:12]}__"
        chunk = shell.run(f"echo {marker}; tail -c +{offset + 1} < {quoted} | head -c {FETCH_CHUNK_BYTES} | base64; "
                          f"echo {marker}", timeout=seconds(60))
        first, last = chunk.output.find(marker), chunk.output.rfind(marker)
        if first == -1 or last <= first:
            raise FetchError(f"transfer of {path!r} from the user's computer was cut off")
        try:
            data += base64.b64decode("".join(chunk.output[first + len(marker):last].split()), validate=True)
        except (ValueError, binascii.Error) as exc:
            raise FetchError(f"transfer of {path!r} was corrupted in transit: {exc}") from exc
    if len(data) != size:
        raise FetchError(f"transfer of {path!r} came back {len(data)} of {size} bytes")
    return bytes(data)


def cli_json(output: str, name: str) -> object | None:
    """The JSON value a `cua-driver call` printed (None when it printed none); "daemon is not running" raises."""
    if "daemon is not running" in output:
        raise RuntimeError(f"cua-driver {name} on the user's computer: its daemon is not running")
    start = min((i for i in (output.find("{"), output.find("[")) if i != -1), default=-1)
    if start != -1:
        with contextlib.suppress(json.JSONDecodeError):
            return json.loads(output[start:])
    return None


def _listed_tools(output: str) -> dict[str, JsonObject]:
    """The `tools/list` entries in the MCP replies one exec printed (one JSON-RPC message per line), by name."""
    for line in output.splitlines():
        with contextlib.suppress(ValueError):
            message = json.loads(line)
            if isinstance(message, dict) and message.get("id") == 2:
                tools = (message.get("result") or {}).get("tools") or []
                return {t["name"]: t for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str)}
    return {}


def _result(parsed: object, shot: bytes | None) -> JsonObject:
    """A `cua-driver call` JSON body as the MCP result `Cua` reads: its structured content, the tree as text, the
    screenshot as an image part."""
    if not isinstance(parsed, dict):
        return {"content": [], "structuredContent": {}, "isError": False}
    content: list[JsonValue] = []
    text = parsed.get("tree_markdown")
    if isinstance(text, str):
        count = parsed.get("element_count")
        content.append({"type": "text", "text": text if count is None else f"{count} elements\n{text}"})
    inline = parsed.get("screenshot_png_b64")
    if isinstance(inline, str) and inline:
        content.append({"type": "image", "data": inline, "mimeType": "image/png"})
    elif shot is not None:
        content.append({"type": "image", "data": base64.b64encode(shot).decode("ascii"), "mimeType": "image/png"})
    return {"content": content, "structuredContent": parsed,
            "isError": parsed.get("isError") is True or parsed.get("is_error") is True}


class DeviceDriver:
    """`Cua`'s client for a driver on the user's computer. *shell* gives the shell of the tool call in progress
    (each call carries its own grant)."""

    def __init__(self, shell: Callable[[], Shell], temp_dir: str, *, windows: bool = False) -> None:
        self._shell = shell
        self._windows = windows
        self._temp_dir = temp_dir.rstrip("/") or "/tmp"
        sock_dir = self._temp_dir if windows or len(self._temp_dir) <= _SOCKET_DIR_MAX else "/tmp"
        token = uuid.uuid4().hex
        name = "hcua-" + (token if windows else token[:10])
        self._file_prefix = f"{sock_dir}/{name}.sock"
        # Git Bash -c can collapse leading backslashes; Win32 accepts the forward-slash pipe name.
        self._socket = f"//./pipe/{name}" if windows else self._file_prefix
        self._lock = threading.RLock()
        self.started = False
        self.tools: dict[str, JsonObject] = {}

    def _run(self, script: str, *, timeout: Seconds, stdin: str | None = None) -> Ran:
        return self._shell().run(script, timeout=seconds(max(1, int(timeout))), stdin=stdin)

    @property
    def _heartbeat(self) -> str:
        return shlex.quote(self._file_prefix + ".alive")

    def _driver(self, *args: str) -> str:
        return " ".join(shlex.quote(a) for a in (DRIVER, *args, "--socket", self._socket))

    def _watched_serve(self) -> str:
        """The daemon, under a watchdog that stops it once no call touched its heartbeat for `_IDLE_EXIT_MIN`
        minutes: nothing here can reach it after the app quits or the chat's grant ended, so it must not outlive
        its use. It always runs in cua-driver's standard mode: nothing on the agent's side lifts the driver's own
        ceilings on someone's personal machine."""
        serve = self._driver("serve", "--no-permissions-gate", "--permission-mode", "standard")
        return (f"{serve} & d=$!; while kill -0 $d 2>/dev/null; do sleep 30; "
                f"if [ ! -e {self._heartbeat} ] || [ -n \"$(find {self._heartbeat} -mmin +{_IDLE_EXIT_MIN} "
                f"2>/dev/null)\" ]; then {self._driver('stop')} >/dev/null 2>&1; kill $d 2>/dev/null; fi; done; "
                f"rm -f {self._heartbeat}")

    def start(self, timeout: Seconds = _START_TIMEOUT_S) -> None:
        with self._lock:
            if self.started:
                return
            log = shlex.quote(self._file_prefix + ".log")
            serve = (f"touch {self._heartbeat}; {self._driver('status')} >/dev/null 2>&1 || "
                     f"{{ nohup sh -c {shlex.quote(self._watched_serve())} >{log} 2>&1 </dev/null & }}\n"
                     f"for _ in $(seq 1 60); do {self._driver('status')} >/dev/null 2>&1 && exit 0; sleep 0.5; done\n"
                     f"echo 'cua-driver did not start on this computer'; tail -5 {log}; exit 1")
            started = self._run(serve, timeout=timeout)
            if started.code != 0:
                raise RuntimeError(f"cua-driver could not start on the user's computer: {started.output[-400:]}")
            listed = self._run(self._driver("mcp"), timeout=timeout, stdin=_MCP_LIST_TOOLS)
            self.tools = _listed_tools(listed.output)
            self.started = True

    def accepts(self, tool: str, prop: str) -> bool:
        schema = (self.tools.get(tool) or {}).get("inputSchema") or {}
        properties = schema.get("properties") if isinstance(schema, Mapping) else None
        return isinstance(properties, Mapping) and prop in properties

    def call(self, name: str, arguments: Mapping[str, object], timeout: Seconds = _CALL_TIMEOUT_S) -> JsonObject:
        with self._lock:
            if not self.started:
                self.start()
            args, remote_shot = dict(arguments), None
            if name in _SHOT_TOOLS and (name == "get_window_state" or self.accepts(name, "screenshot_out_file")):
                filename = f"hermes-cua-shot-{uuid.uuid4().hex[:12]}.png"
                # The CLI runs in temp_dir. Native Windows cannot resolve a Git Bash /c/... path inside JSON.
                remote_shot = args.setdefault("screenshot_out_file",
                                              filename if self._windows else f"{self._temp_dir}/{filename}")
            ran = self._run(f"touch {self._heartbeat}; {self._driver('call', name, json.dumps(args))}",
                            timeout=seconds(max(15.0, timeout)))
            output = ran.output.strip()
            try:
                parsed = cli_json(output, name)
            except RuntimeError:
                self.started = False   # the daemon died: the next call starts a fresh one; this one is not replayed
                raise
            if parsed is None:
                raise RuntimeError(f"cua-driver {name} on the user's computer printed no JSON: {output[-300:]}")
            if not isinstance(parsed, dict) or parsed.get("screenshot_png_b64"):
                return _result(parsed, None)
            # Our generated file through Git Bash, not the extended Windows path the driver returns.
            if self._windows and remote_shot and "screenshot_out_file" not in arguments:
                shot = f"{self._temp_dir}/{remote_shot}"
            else:
                shot = parsed.get("screenshot_file_path") or remote_shot
            if not isinstance(shot, str) or not shot:
                return _result(parsed, None)
            try:
                data = fetch(self._shell(), shot, SHOT_MAX_BYTES)
            except FetchError:
                if parsed.get("screenshot_file_path"):
                    raise   # the driver wrote one and it did not arrive: say so, never a silent blank capture
                return _result(parsed, None)   # this call wrote no screenshot
            self._run(f"rm -f {shlex.quote(shot)}", timeout=seconds(10))
            return _result({**parsed, "screenshot_file_path": ""}, data)

    def can_run_unasked(self) -> bool:
        return self._shell().can_run_unasked()

    def dead(self) -> bool:
        return not self.started

    def close(self) -> None:
        """Stop the daemon, when a grant is held to do it with (asking the person at chat close is wrong): else its
        watchdog stops it."""
        with self._lock:
            if not self.started:
                return
            self.started = False
            if not self.can_run_unasked():
                return
            with contextlib.suppress(Exception):   # the app or its connection may already be gone
                self._run(f"{self._driver('stop')} >/dev/null 2>&1; rm -f {self._heartbeat} "
                          f"{shlex.quote(self._file_prefix + '.log')}", timeout=seconds(15))
