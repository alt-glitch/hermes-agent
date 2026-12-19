"""Chrome DevTools Protocol over a WebSocket (`websockets`' threaded client, imported on first use).

`call_once` is one stateless call: a fresh connection, an optional flattened attach to a tab, one
command. `Connection` is a live socket with a reader thread that hands responses to their callers
and events to one handler; the supervisor builds on it.
"""

import itertools
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from hermes.core.redact import cdp_url

logger = logging.getLogger(__name__)

Event = Callable[[str, dict[str, Any], str | None], None]


class CdpError(RuntimeError):
    pass


class Disconnected(OSError):
    """The browser's DevTools socket failed (its handshake, or it closed mid-call): a network error like any other,
    so a caller that handles a refused connection handles this one too."""


def redact_cdp_url(text: object) -> str:
    """A CDP endpoint's path token, credential parameters and password can drive a remote browser:
    never echo them (the kernel's one rule, `hermes.core.redact.cdp_url`)."""
    return cdp_url(text)


def _proxy(url: str, environ: Mapping[str, str]) -> str | None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host in ("localhost", "::1") or host.startswith("127."):
        return None
    lowered = {k.lower(): v for k, v in environ.items() if k.lower().endswith("_proxy")}
    for entry in (lowered.get("no_proxy") or "").split(","):
        entry = entry.strip().lstrip(".").lower()
        if entry == "*" or (entry and (host == entry or host.endswith("." + entry))):
            return None
    return lowered.get("https_proxy" if parts.scheme == "wss" else "http_proxy") or lowered.get("all_proxy") or None


def connect(url: str, environ: Mapping[str, str], timeout: float) -> Any:
    from websockets.sync.client import connect as ws_connect

    return ws_connect(url, open_timeout=timeout, close_timeout=5, ping_interval=None, max_size=None,
                      compression=None, proxy=_proxy(url, environ))


def call_once(url: str, method: str, params: Mapping[str, Any], target_id: str | None, timeout: float,
              environ: Mapping[str, str]) -> dict[str, Any]:
    """One CDP command on a fresh connection; with *target_id*, inside a flattened session on that tab. A socket
    that fails raises `Disconnected`."""
    from websockets.exceptions import WebSocketException

    try:
        return _call_once(url, method, params, target_id, timeout, environ)
    except WebSocketException as error:
        raise Disconnected(str(error)) from error


def _call_once(url: str, method: str, params: Mapping[str, Any], target_id: str | None, timeout: float,
               environ: Mapping[str, str]) -> dict[str, Any]:
    with connect(url, environ, timeout) as ws:
        ids = itertools.count(1)

        def send(request: dict[str, Any], what: str) -> dict[str, Any]:
            call_id = next(ids)
            ws.send(json.dumps({"id": call_id, **request}))
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Timed out {what}")
                message = json.loads(ws.recv(timeout=remaining))
                if message.get("id") == call_id:
                    return message

        request: dict[str, Any] = {"method": method, "params": dict(params or {})}
        if target_id:
            attached = send({"method": "Target.attachToTarget", "params": {"targetId": target_id, "flatten": True}},
                            f"attaching to target {target_id}")
            if "error" in attached:
                raise CdpError(f"Target.attachToTarget failed: {attached['error']}")
            session = (attached.get("result") or {}).get("sessionId")
            if not session:
                raise CdpError("Target.attachToTarget did not return a sessionId")
            request["sessionId"] = session
        reply = send(request, f"waiting for response to {method}")
        if "error" in reply:
            raise CdpError(f"CDP error: {reply['error']}")
        return reply.get("result") or {}


@dataclass
class _Waiter:
    done: threading.Event = field(default_factory=threading.Event)
    reply: dict[str, Any] | None = None


class Connection:
    """A live CDP socket. `call` may run on any thread except the reader's (`on_event` runs there, so an
    event handler that needs a call hands it to another thread)."""

    def __init__(self, url: str, environ: Mapping[str, str], on_event: Event, timeout: float = 10.0) -> None:
        self.url = url
        self._ws = connect(url, environ, timeout)
        self._ids = itertools.count(1)
        self._waiting: dict[int, _Waiter] = {}
        self._lock = threading.Lock()
        self._on_event = on_event
        self.closed = threading.Event()
        self._reader = threading.Thread(target=self._read, name="cdp-reader", daemon=True)
        self._reader.start()

    def call(self, method: str, params: Mapping[str, Any] | None = None, *, session: str | None = None,
             timeout: float = 10.0) -> dict[str, Any]:
        if self.closed.is_set():
            raise CdpError("the CDP connection is closed")
        call_id = next(self._ids)
        waiter = _Waiter()
        with self._lock:
            self._waiting[call_id] = waiter
        message: dict[str, Any] = {"id": call_id, "method": method, "params": dict(params or {})}
        if session:
            message["sessionId"] = session
        try:
            self._ws.send(json.dumps(message))
            if not waiter.done.wait(timeout):
                raise TimeoutError(f"Timed out waiting for response to {method}")
        finally:
            with self._lock:
                self._waiting.pop(call_id, None)
        reply = waiter.reply or {}
        if "error" in reply:
            raise CdpError(f"CDP error: {reply['error']}")
        if reply.get("closed"):
            raise CdpError("the CDP connection closed")
        return reply.get("result") or {}

    def _read(self) -> None:
        try:
            for raw in self._ws:
                try:
                    message = json.loads(raw)
                except ValueError:
                    continue
                if "id" in message:
                    with self._lock:
                        waiter = self._waiting.get(message["id"])
                    if waiter is not None:
                        waiter.reply = message
                        waiter.done.set()
                elif isinstance(message.get("method"), str):
                    try:
                        self._on_event(message["method"], message.get("params") or {}, message.get("sessionId"))
                    except Exception:
                        logger.debug("CDP event handler failed for %s", message["method"], exc_info=True)
        except Exception as exc:
            logger.debug("CDP reader ended: %s", redact_cdp_url(exc))
        finally:
            self.closed.set()
            with self._lock:
                for waiter in self._waiting.values():
                    waiter.reply = {"closed": True}
                    waiter.done.set()

    def close(self) -> None:
        try:
            self._ws.close()
        except Exception:
            logger.debug("closing the CDP socket failed", exc_info=True)
        self._reader.join(timeout=5)
        self.closed.set()
