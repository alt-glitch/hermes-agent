"""Point-to-point requests for the Desktop window that submitted a turn.

A browser page and terminal belong to one renderer. Unlike a chat event, an operation on that
window must never be replayed, answered by another subscriber, or restored from the journal.
Queued turns keep the connection they arrived on. Disconnection cancels its waiters.
"""

import json
import threading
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


@dataclass(slots=True)
class _Pending:
    done: threading.Event = field(default_factory=threading.Event)
    result: dict[str, Any] | None = None
    error: str = "The Desktop window is no longer connected."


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
            else:
                pending.error = "Malformed Desktop reply."
            pending.done.set()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for pending in self._pending.values():
                pending.done.set()
            self._pending.clear()
