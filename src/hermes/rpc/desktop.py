"""Point-to-point requests for the Desktop window that submitted a turn.

A browser page and terminal belong to one renderer. Unlike a chat event, an operation on that
window must never be replayed, answered by another subscriber, or restored from the journal.
Queued turns keep the connection they arrived on. Disconnection cancels its waiters.
"""

import contextlib
import json
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from hermes.core.units import Seconds, seconds

if TYPE_CHECKING:
    from hermes.model import Cancel
    from hermes.rpc.types import SessionId
    from hermes.tools.registry.types import Desktop


ANSWER_TIMEOUT = seconds(15)
"""How long a tool waits for the Desktop window to answer one request."""


_POLL = 0.1
"""How often a `request` waiter checks its caller's stop signal (a plain callable, not a `Cancel`)."""


class DesktopError(Exception):
    """A request the Desktop answered with an error (`code` as it sent it; 0 when nothing answered)."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(slots=True)
class _Pending:
    done: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] | None = None
    error: str = "The Desktop window is no longer connected."
    code: int = 0


class DesktopRequests:
    def __init__(self, send: Callable[[str], None], methods: tuple[str, ...], *,
                 timeout: Seconds = ANSWER_TIMEOUT) -> None:
        self._send = send
        self._methods = methods
        self._timeout = timeout
        self._lock = threading.Lock()
        self._closed = False
        self._pending: dict[str, _Pending] = {}

    def bind(self, session: SessionId, cancel: Cancel, *, cwd: Path | None = None) -> Desktop:
        """Scope a tool callback to its own chat and interrupt signal."""
        def ask(method: str, params: Mapping[str, Any]) -> dict[str, Any]:
            if method not in self._methods:
                raise RuntimeError(f"The connected Desktop window does not support {method}.")
            # A relative file belongs to the tool's directory, not Electron's.
            url = params.get("url")
            if (method in ("preview.open", "preview.close") and cwd and isinstance(url, str) and url
                    and (not urlsplit(url).scheme or Path(url).drive)):
                params = {**params, "url": (cwd / Path(url).expanduser()).as_uri()}
            key = f"desktop:{uuid.uuid4().hex}"
            message = json.dumps({"jsonrpc": "2.0", "id": key, "method": method,
                                  "params": {"session": session, "args": dict(params)}}, allow_nan=False)
            pending = _Pending()
            with self._lock:
                if self._closed:
                    raise RuntimeError(pending.error)
                self._pending[key] = pending
            try:
                with cancel.on_cancel(pending.done.set):
                    if not pending.done.is_set():
                        self._send(message)
                    if not pending.done.wait(self._timeout):
                        raise TimeoutError(f"No reply to {method} from Desktop.")
                    if cancel.is_set:
                        raise RuntimeError("The turn was interrupted.")
                    if pending.result is None:
                        raise RuntimeError(pending.error)
                    return pending.result
            finally:
                with self._lock:
                    self._pending.pop(key, None)
        return ask

    def request(self, session: SessionId, method: str, params: Mapping[str, Any], *, timeout: Seconds,
                cancelled: Callable[[], bool]) -> dict[str, Any]:
        """One request that may wait long (a consent card) and is stopped by *cancelled*: the result object, or
        `DesktopError` with the code the Desktop sent (0: nothing answered, the window went away, the caller
        stopped waiting; the window is then told `desktop.cancel` so a card it shows goes away)."""
        if method not in self._methods:
            raise DesktopError(0, f"The connected Desktop window does not support {method}.")
        key = f"desktop:{uuid.uuid4().hex}"
        message = json.dumps({"jsonrpc": "2.0", "id": key, "method": method,
                              "params": {"session": session, "args": dict(params)}}, allow_nan=False)
        pending = _Pending()
        with self._lock:
            if self._closed:
                raise DesktopError(0, pending.error)
            self._pending[key] = pending
        reason = "timeout"
        try:
            self._send(message)
            deadline = time.monotonic() + timeout
            while not pending.done.wait(_POLL):
                if cancelled():
                    reason = "interrupted"
                    break
                if time.monotonic() >= deadline:
                    break
        finally:
            with self._lock:
                still_open = self._pending.pop(key, None) is pending
        if still_open and not pending.done.is_set():
            with contextlib.suppress(OSError, RuntimeError):
                self._send(json.dumps({"jsonrpc": "2.0", "method": "desktop.cancel",
                                       "params": {"id": key, "reason": reason}}))
            raise DesktopError(0, f"No reply to {method} from Desktop." if reason == "timeout"
                               else "The request was stopped.")
        if pending.result is None:
            raise DesktopError(pending.code, pending.error)
        return pending.result

    def answer(self, key: str, message: Mapping[str, Any]) -> None:
        """Settle at most once on this connection. A late or foreign answer is inert."""
        with self._lock:
            pending = self._pending.pop(key, None)
            if pending is None:
                return
            error = message.get("error")
            result = message.get("result")
            if "error" not in message and isinstance(result, dict):
                pending.result = result
            elif "result" not in message and isinstance(error, dict) and isinstance(error.get("message"), str):
                pending.error = error["message"]
                code = error.get("code")
                pending.code = code if isinstance(code, int) and not isinstance(code, bool) else 0
            else:
                pending.error = "Malformed Desktop reply."
            pending.done.set()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for pending in self._pending.values():
                pending.done.set()
            self._pending.clear()
