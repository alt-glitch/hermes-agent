"""HTTP for model calls: one streaming POST, server-sent events in, classified errors out.

The stdlib client on purpose: a one-shot pays for every import before its first byte, and
`httpx` alone costs ~80 ms to import against ~10 ms here. TLS uses certifi's bundle when it is
installed (standalone Python builds ship without system CA paths); proxies come from the
caller's environment, never for loopback.
"""
from __future__ import annotations

import contextlib
import http.client
import json
import socket
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from hermes.core.endpoint import Endpoint
from hermes.model.cancel import Cancel
from hermes.model.errors import ModelError, classify
from hermes.model.types import AssistantTurn, ChatRequest, Delta, Route
from hermes.model.wire import chat

USER_AGENT = "HermesAgent"
MAX_ERROR_BODY = 64 * 1024


def complete(route: Route, request: ChatRequest, environ: Mapping[str, str], *,
             on_delta: Callable[[Delta], None] | None = None, cancel: Cancel | None = None) -> AssistantTurn:
    """Send one chat request and fold its stream into a turn. Raises `ModelError`, or `Cancelled`
    when *cancel* is set while the request is in flight (the connection is cut at once)."""
    accumulator = chat.Accumulator()
    for event in _post_events(route, chat.body(route, request), environ, cancel or Cancel()):
        for delta in accumulator.feed(event):
            if on_delta is not None:
                on_delta(delta)
    return accumulator.finish_turn()


def _post_events(route: Route, payload: dict[str, Any], environ: Mapping[str, str],
                 cancel: Cancel) -> Iterator[dict[str, Any]]:
    data = json.dumps(payload, ensure_ascii=False).encode()
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream", "User-Agent": USER_AGENT,
               "Authorization": f"Bearer {route.api_key.value}", **dict(route.headers)}
    connection = _connect(route.endpoint, route.timeout, environ)
    try:
        with cancel.on_cancel(lambda: _cut(connection)):
            try:
                connection.request("POST", _target(route.endpoint, connection, "/chat/completions"), data, headers)
                response = connection.getresponse()
                if response.status != 200:
                    raise ModelError(_http_error(response))
                yield from _sse(response)
            except (OSError, http.client.HTTPException, ModelError) as error:
                cancel.check()
                if isinstance(error, ModelError):
                    raise
                raise ModelError(classify(None, f"{type(error).__name__}: {error}")) from error
        cancel.check()  # a cut connection can also read as a clean end of stream
    finally:
        connection.close()


def _cut(connection: http.client.HTTPConnection) -> None:
    """Unblock a read in another thread: shutting the socket down makes its recv return."""
    sock = connection.sock
    if sock is not None:
        with contextlib.suppress(OSError):  # already closed by the other side
            sock.shutdown(socket.SHUT_RDWR)


def _http_error(response: http.client.HTTPResponse) -> Any:
    raw = response.read(MAX_ERROR_BODY).decode("utf-8", "replace")
    message = raw
    try:
        error = json.loads(raw).get("error")
        message = error.get("message", raw) if isinstance(error, dict) else str(error or raw)
    except (ValueError, AttributeError):
        pass
    retry = response.getheader("retry-after")
    try:
        retry_after = float(retry) if retry else None
    except ValueError:
        retry_after = None
    return classify(response.status, message, retry_after)


def _sse(response: http.client.HTTPResponse) -> Iterator[dict[str, Any]]:
    """`data:` lines of an event stream; a read failure mid-stream is a timeout-class error."""
    while True:
        try:
            line = response.readline()
        except (OSError, http.client.HTTPException) as error:
            raise ModelError(classify(None, f"stream interrupted: {error}")) from error
        if not line:
            return
        text = line.decode("utf-8", "replace").strip()
        if not text.startswith("data:"):
            continue
        data = text[5:].strip()
        if data == "[DONE]":
            return
        try:
            event = json.loads(data)
        except ValueError:
            continue
        if isinstance(event, dict) and isinstance(event.get("error"), dict):
            raise ModelError(classify(None, str(event["error"].get("message") or event["error"])))
        if isinstance(event, dict):
            yield event


def _connect(endpoint: Endpoint, timeout: float, environ: Mapping[str, str]) -> http.client.HTTPConnection:
    proxy = None if endpoint.is_loopback else _proxy_for(endpoint, environ)
    target_host, target_port = (proxy.host, proxy.port) if proxy and proxy.scheme == "http" and \
        endpoint.scheme == "http" else (endpoint.host, endpoint.port)
    if endpoint.scheme == "https":
        connection: http.client.HTTPConnection = http.client.HTTPSConnection(
            proxy.host if proxy else endpoint.host, proxy.port if proxy else endpoint.port,
            timeout=timeout, context=_tls())
        if proxy:
            connection.set_tunnel(endpoint.host, endpoint.port)
        return connection
    return http.client.HTTPConnection(target_host, target_port, timeout=timeout)


def _target(endpoint: Endpoint, connection: http.client.HTTPConnection, suffix: str) -> str:
    """A plain-http proxy takes the absolute URL; everything else the path."""
    path = f"{endpoint.path}{suffix}" + (f"?{endpoint.query}" if endpoint.query else "")
    if endpoint.scheme == "http" and connection.host != endpoint.host:
        return f"{endpoint.url}{suffix}"
    return path


def _proxy_for(endpoint: Endpoint, environ: Mapping[str, str]) -> Endpoint | None:
    lowered = {key.lower(): value for key, value in environ.items() if key.lower().endswith("_proxy")}
    raw = lowered.get(f"{endpoint.scheme}_proxy") or lowered.get("all_proxy")
    if not raw:
        return None
    for entry in (lowered.get("no_proxy") or "").split(","):
        entry = entry.strip().lstrip(".").lower()
        if entry == "*" or (entry and (endpoint.host == entry or endpoint.host.endswith("." + entry))):
            return None
    try:
        return Endpoint.parse(raw if "://" in raw else f"http://{raw}")
    except ValueError:
        return None


def _tls():
    import ssl

    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())
