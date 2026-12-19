"""A Model Context Protocol client over a child's stdio (newline-delimited JSON-RPC 2.0), enough for
cua-driver: `initialize`, `tools/list`, `tools/call`. The child starts through the tools' spawn
primitive, so closing the client ends its whole process tree (TS13). One reader thread hands each
response to its caller; stderr is drained into a short tail for error messages.
"""

import errno
import itertools
import json
import selectors
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from hermes.core.units import Seconds, seconds
from hermes.tools.exec.spawn import Child, Stdin, read_some, spawn

PROTOCOL = "2025-06-18"
_TAIL = 4000


class McpError(RuntimeError):
    pass


@dataclass
class _Waiter:
    done: threading.Event = field(default_factory=threading.Event)
    reply: dict[str, Any] | None = None


CALL_TIMEOUT_S = seconds(30)
type ToolResult = dict[str, Any]
"""An MCP `tools/call` result: `content` parts, `structuredContent`, `isError`."""


class Driver(Protocol):
    """What `Cua` speaks to: cua-driver over MCP stdio on this host (`McpClient`), or over its CLI on the user's
    computer (`device_driver.DeviceDriver`)."""

    def start(self) -> None: ...

    def accepts(self, tool: str, prop: str) -> bool: ...

    def call(self, name: str, arguments: Mapping[str, object], timeout: Seconds = ...) -> ToolResult: ...

    def dead(self) -> bool:
        """The driver went away: the next call needs a fresh client."""
        ...

    def can_run_unasked(self) -> bool:
        """Whether a call now runs without asking the person (closing must not ask)."""
        ...

    def close(self) -> None: ...


class McpClient:
    def __init__(self, argv: Sequence[str], env: Mapping[str, str], cwd: str) -> None:
        self.child: Child = spawn(argv, cwd=cwd, env=env, stdin=Stdin.PIPE, merge=False)
        self._ids = itertools.count(1)
        self._waiting: dict[int, _Waiter] = {}
        self._lock = threading.Lock()
        self._write = threading.Lock()
        self.stderr = ""
        self.tools: dict[str, dict[str, Any]] = {}
        self._reader = threading.Thread(target=self._read, name="mcp-stdio", daemon=True)
        self._reader.start()

    def start(self, timeout: float = 30.0) -> None:
        self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                    "clientInfo": {"name": "hermes", "version": "1"}}, timeout)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        listed = self.request("tools/list", {}, timeout)
        self.tools = {t["name"]: t for t in listed.get("tools") or [] if isinstance(t, dict) and "name" in t}

    def accepts(self, tool: str, prop: str) -> bool:
        schema = (self.tools.get(tool) or {}).get("inputSchema") or {}
        return prop in (schema.get("properties") or {})

    def call(self, name: str, arguments: Mapping[str, object], timeout: Seconds = CALL_TIMEOUT_S) -> ToolResult:
        return self.request("tools/call", {"name": name, "arguments": dict(arguments)}, timeout)

    def request(self, method: str, params: Mapping[str, object], timeout: float) -> ToolResult:
        call_id = next(self._ids)
        waiter = _Waiter()
        with self._lock:
            self._waiting[call_id] = waiter
        try:
            self._send({"jsonrpc": "2.0", "id": call_id, "method": method, "params": dict(params)})
            if not waiter.done.wait(timeout):
                raise TimeoutError(f"cua-driver did not answer {method} within {timeout:g}s")
        finally:
            with self._lock:
                self._waiting.pop(call_id, None)
        reply = waiter.reply or {}
        if reply.get("closed"):
            raise McpError("cua-driver exited" + (f": {self.stderr.strip()[-500:]}" if self.stderr.strip() else ""))
        if "error" in reply:
            raise McpError(str((reply["error"] or {}).get("message") or reply["error"]))
        return reply.get("result") or {}

    def _send(self, message: dict[str, Any]) -> None:
        data = (json.dumps(message) + "\n").encode()
        with self._write:
            while data:
                try:
                    data = data[self.child.write(data):]
                except BlockingIOError:
                    time.sleep(0.005)
                except OSError as exc:
                    raise McpError("cua-driver closed its input") if exc.errno == errno.EPIPE else exc from exc

    def _read(self) -> None:
        sel = selectors.DefaultSelector()
        sel.register(self.child.fd, selectors.EVENT_READ)
        if self.child.err_fd is not None:
            sel.register(self.child.err_fd, selectors.EVENT_READ)
        buffer = b""
        try:
            while sel.get_map():
                for key, _ in sel.select(0.5):
                    chunk = read_some(key.fd)
                    if chunk is None:
                        sel.unregister(key.fd)
                    elif key.fd == self.child.err_fd:
                        self.stderr = (self.stderr + chunk.decode("utf-8", "replace"))[-_TAIL:]
                    else:
                        buffer += chunk
                        *lines, buffer = buffer.split(b"\n")
                        for line in lines:
                            self._dispatch(line)
                if self.child.poll() is not None and not sel.get_map():
                    break
        except (OSError, ValueError):
            pass
        finally:
            sel.close()
            with self._lock:
                for waiter in self._waiting.values():
                    waiter.reply = {"closed": True}
                    waiter.done.set()

    def _dispatch(self, line: bytes) -> None:
        try:
            message = json.loads(line)
        except ValueError:
            return
        if not isinstance(message, dict) or "id" not in message or "method" in message:
            return
        with self._lock:
            waiter = self._waiting.get(message["id"])
        if waiter is not None:
            waiter.reply = message
            waiter.done.set()

    def dead(self) -> bool:
        return self.child.poll() is not None

    def can_run_unasked(self) -> bool:
        return True

    def close(self) -> None:
        self.child.close_stdin()
        self.child.kill(grace=1.0)
        self._reader.join(timeout=2)
        self.child.close()
