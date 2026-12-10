"""HTTP for model calls: one streaming POST, server-sent events (or AWS's event stream) in, classified
errors out. A request to Bedrock is signed here, over the exact bytes it sends.

The stdlib client on purpose: a one-shot pays for every import before its first byte, and
`httpx` alone costs ~80 ms to import against ~10 ms here. TLS uses certifi's bundle when it is
installed (standalone Python builds ship without system CA paths); proxies come from the
caller's environment, never for loopback.
"""
from __future__ import annotations

import contextlib
import datetime
import http.client
import json
import socket
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from hermes.core.endpoint import Endpoint
from hermes.model import wire
from hermes.model.cancel import Cancel
from hermes.model.errors import ModelError, classify
from hermes.model.types import AssistantTurn, ChatRequest, Delta, HttpRequest, Route
from hermes.model.wire._sse import Decoder

MAX_ERROR_BODY = 64 * 1024


def complete(route: Route, request: ChatRequest, environ: Mapping[str, str], *,
             on_delta: Callable[[Delta], None] | None = None, cancel: Cancel | None = None) -> AssistantTurn:
    """Send one chat request and fold its stream into a turn. Raises `ModelError`, or `Cancelled`
    when *cancel* is set while the request is in flight (the connection is cut at once)."""
    accumulator = wire.accumulator(route, request)
    for event in _post_events(route, wire.build_request(route, request), environ, cancel or Cancel()):
        for delta in accumulator.feed(event):
            if on_delta is not None:
                on_delta(delta)
    return accumulator.finish_turn()


def _post_events(route: Route, request: HttpRequest, environ: Mapping[str, str],
                 cancel: Cancel) -> Iterator[dict[str, Any]]:
    data = json.dumps(request.body, ensure_ascii=False).encode()
    headers = {"User-Agent": f"HermesAgent/{route.client_version}", **dict(request.headers)}
    target = Endpoint.parse(request.url)
    if target.host.endswith(".amazonaws.com"):  # the AWS modules load only for AWS
        from hermes.model import _aws

        if _aws.signs(target):  # over the exact bytes and path sent, so here and not in the pure builder
            headers = _aws.authorize(request.method, target.request_url, headers, data, environ,
                                     datetime.datetime.now(datetime.UTC))
    connection = _connect(target, request.timeout.read, environ)
    try:
        with cancel.on_cancel(lambda: _cut(connection)):
            try:
                connection.request(request.method, _target(target, connection), data, headers)
                response = connection.getresponse()
                if response.status != 200:
                    raise ModelError(_http_error(response))
                is_aws = (response.getheader("content-type") or "").startswith("application/vnd.amazon.eventstream")
                yield from _aws_events(response) if is_aws else _sse(response)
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
    message, code = raw, ""
    try:
        parsed = json.loads(raw)
        error = parsed.get("error")
        message = error.get("message", raw) if isinstance(error, dict) else str(error or raw)
        code = str(error.get("code") or error.get("type") or "") if isinstance(error, dict) else ""
        if error is None and isinstance(aws := parsed.get("message") or parsed.get("Message"), str):
            # AWS names the error in a header and puts only `message` in the body.
            kind = (response.getheader("x-amzn-errortype") or "").partition(":")[0]
            message = f"{kind}: {aws}" if kind else aws
    except (ValueError, AttributeError):
        pass
    retry = response.getheader("retry-after")
    try:
        retry_after = float(retry) if retry else None
    except ValueError:
        retry_after = None
    return classify(response.status, message, retry_after, code=code)


def _sse(response: http.client.HTTPResponse) -> Iterator[dict[str, Any]]:
    """The stream's events; a read failure mid-stream is a timeout-class error, an error event raises."""
    decoder = Decoder()
    while not decoder.done:
        try:
            chunk = response.read1(65536)
        except (OSError, http.client.HTTPException) as error:
            raise ModelError(classify(None, f"stream interrupted: {error}")) from error
        events = decoder.feed(chunk) if chunk else decoder.close()
        for event in events:
            yield _checked(event)
        if not chunk:
            return


def _aws_events(response: http.client.HTTPResponse) -> Iterator[dict[str, Any]]:
    """Bedrock's framed stream: Converse events, or the Anthropic events InvokeModel chunks carry."""
    from hermes.model.wire import _eventstream

    decoder = _eventstream.Decoder()
    while True:
        try:
            chunk = response.read1(65536)
        except (OSError, http.client.HTTPException) as error:
            raise ModelError(classify(None, f"stream interrupted: {error}")) from error
        if not chunk:
            decoder.close()
            return
        for message in decoder.feed(chunk):
            if (event := _eventstream.bedrock_event(message)) is not None:
                yield _checked(event)


def _checked(event: dict[str, Any]) -> dict[str, Any]:
    """An error event mid-stream raises, classified."""
    if isinstance(event.get("error"), dict):
        error = event["error"]
        code = str(error.get("code") or error.get("type") or "")
        raise ModelError(classify(None, str(error.get("message") or error), code=code))
    return event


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


def _target(endpoint: Endpoint, connection: http.client.HTTPConnection) -> str:
    """A plain-http proxy takes the absolute URL; everything else the path."""
    path = (endpoint.path or "/") + (f"?{endpoint.query}" if endpoint.query else "")
    if endpoint.scheme == "http" and connection.host != endpoint.host:
        return endpoint.url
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
