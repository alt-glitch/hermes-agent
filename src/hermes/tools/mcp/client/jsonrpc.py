"""JSON-RPC 2.0 over one MCP transport.

`Session.request` sends a request and blocks its caller until the reply, the deadline, the
caller's `Cancel`, or the end of the transport. A request is never re-sent here: a transport that
dies while a request is in flight fails that request with `Closed(in_flight=True)`, and whether to
try again is the caller's decision (a write may already have happened).

Requests from the server (elicitation, sampling, roots, ping) run on their own thread, so a
question to the user never blocks the reader; notifications go to `on_notify`.
"""

import itertools
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from hermes.model import Cancel, Cancelled

logger = logging.getLogger(__name__)

METHOD_NOT_FOUND = -32601
INTERNAL_ERROR = -32603


class RpcError(Exception):
    """The server answered with a JSON-RPC error."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


class Closed(Exception):
    """The transport ended. `in_flight`: the request had been sent, so it may have run."""

    def __init__(self, detail: str, *, in_flight: bool = False) -> None:
        super().__init__(detail)
        self.in_flight = in_flight


class HttpRefused(Exception):
    """An HTTP transport got a status other than success. 401 carries the challenge header;
    404 on a session means the server forgot it (a restart)."""

    def __init__(self, status: int, detail: str, *, challenge: str = "", sent: bool = True) -> None:
        super().__init__(f"HTTP {status}: {detail}" if detail else f"HTTP {status}")
        self.status, self.challenge, self.sent = status, challenge, sent


Deliver = Callable[[Mapping[str, Any]], None]
Fail = Callable[[Any, BaseException], None]   # (request id, or None for the whole transport, why)


class Transport(Protocol):
    def start(self, deliver: Deliver, fail: Fail) -> None: ...
    def send(self, message: Mapping[str, Any]) -> None: ...
    def close(self) -> None: ...


@dataclass(slots=True)
class _Slot:
    done: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: BaseException | None = None

    def settle(self, result: Any = None, error: BaseException | None = None) -> None:
        if not self.done.is_set():
            self.result, self.error = result, error
            self.done.set()


ServerRequest = Callable[[str, Mapping[str, Any]], Any]


class Session:
    def __init__(self, transport: Transport, *, on_request: ServerRequest,
                 on_notify: Callable[[str, Mapping[str, Any]], None],
                 on_closed: Callable[[BaseException], None] = lambda _e: None) -> None:
        self._transport = transport
        self._lifetime = threading.Lock()  # Serialize transport startup and disposal independently of replies.
        self._disposed = False
        self._on_request, self._on_notify, self._on_closed = on_request, on_notify, on_closed
        self._ids = itertools.count(1)
        self._pending: dict[Any, _Slot] = {}
        self._lock = threading.Lock()
        self._closed: BaseException | None = None

    def start(self) -> None:
        with self._lifetime:
            if self._disposed:
                raise Closed("the MCP session was closed")
            self._transport.start(self._deliver, self._fail)

    @property
    def closed(self) -> BaseException | None:
        return self._closed

    def request(self, method: str, params: Mapping[str, Any] | None = None, *, timeout: float,
                cancel: Cancel | None = None) -> Any:
        """The `result` of *method*. Raises `RpcError`, `Closed`, `HttpRefused`, `TimeoutError`
        or `Cancelled`."""
        rid, slot, began = next(self._ids), _Slot(), time.monotonic()
        with self._lock:
            if self._closed is not None:
                raise Closed(str(self._closed))
            self._pending[rid] = slot
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            message["params"] = dict(params)
        try:
            self._transport.send(message)
            with (cancel or Cancel()).on_cancel(lambda: slot.settle(error=Cancelled("interrupted"))):
                finished = slot.done.wait(timeout)
        finally:
            with self._lock:
                self._pending.pop(rid, None)
        if not finished or isinstance(slot.error, Cancelled):
            self._abandon(rid, "timeout" if not finished else "interrupted")
            if not finished:
                raise TimeoutError(f"MCP call timed out after {time.monotonic() - began:.1f}s "
                                   f"(configured timeout: {float(timeout):.1f}s)")
        if slot.error is not None:
            raise slot.error
        return slot.result

    def _abandon(self, rid: int, reason: str) -> None:
        try:
            self.notify("notifications/cancelled", {"requestId": rid, "reason": reason})
        except Exception:
            logger.debug("could not send the cancellation of request %s", rid, exc_info=True)

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = dict(params)
        self._transport.send(message)

    def close(self) -> None:
        self._fail(None, Closed("the MCP session was closed"))
        with self._lifetime:
            if not self._disposed:
                self._disposed = True
                self._transport.close()

    # --- what the transport hands back --------------------------------------------------------

    def _fail(self, rid: Any, error: BaseException) -> None:
        first = False
        with self._lock:
            if rid is None:
                first = self._closed is None
                self._closed = self._closed or error
                slots, self._pending = list(self._pending.values()), {}
            else:
                slots = [s for s in [self._pending.get(rid)] if s is not None]
        if rid is None and isinstance(error, Closed) and not error.in_flight:
            error = Closed(str(error), in_flight=True)   # every pending request had been sent
        if first:
            self._on_closed(error)  # Retire the session before a waiting caller asks for a replacement.
        for slot in slots:
            slot.settle(error=error)

    def _deliver(self, message: Mapping[str, Any]) -> None:
        if "id" in message and ("result" in message or "error" in message) and "method" not in message:
            with self._lock:
                slot = self._pending.get(message["id"])
            if slot is None:
                return
            error = message.get("error")
            if isinstance(error, Mapping):
                slot.settle(error=RpcError(int(error.get("code") or INTERNAL_ERROR), str(error.get("message") or ""),
                                           error.get("data")))
            else:
                slot.settle(result=message.get("result"))
            return
        method = message.get("method")
        if not isinstance(method, str):
            return
        raw = message.get("params")
        params: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
        if "id" in message:
            threading.Thread(target=self._answer, args=(message["id"], method, params), daemon=True,
                             name=f"mcp-server-request-{method}").start()
        else:
            try:
                self._on_notify(method, params)
            except Exception:
                logger.debug("MCP notification %s handler failed", method, exc_info=True)

    def _answer(self, rid: Any, method: str, params: Mapping[str, Any]) -> None:
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": rid}
        try:
            reply["result"] = self._on_request(method, params)
        except RpcError as error:
            reply["error"] = {"code": error.code, "message": error.message}
        except Exception as error:
            logger.warning("MCP server request %s failed: %s", method, error)
            reply["error"] = {"code": INTERNAL_ERROR, "message": str(error) or type(error).__name__}
        try:
            self._transport.send(reply)
        except Exception:
            logger.debug("could not answer MCP server request %s", method, exc_info=True)


def parse_lines(buffer: bytearray, deliver: Deliver) -> None:
    """Hand every complete newline-delimited JSON message in *buffer* to *deliver*."""
    while (end := buffer.find(b"\n")) >= 0:
        line = bytes(buffer[:end]).strip()
        del buffer[:end + 1]
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            logger.debug("MCP stdio: skipping a line that is not JSON: %.200r", line)
            continue
        for item in message if isinstance(message, list) else [message]:
            if isinstance(item, Mapping):
                deliver(item)
