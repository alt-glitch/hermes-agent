"""HTTP for model calls: one streaming POST, server-sent events (or AWS's event stream) in, classified
errors out. A request to Bedrock is signed here, over the exact bytes it sends.

The stdlib client on purpose: a one-shot pays for every import before its first byte, and
`httpx` alone costs ~80 ms to import against ~10 ms here. TLS trusts the machine's store (certifi's
bundle only where the interpreter finds none); proxies come from the caller's environment, never
for loopback.
"""
from __future__ import annotations

import contextlib
import datetime
import http.client
import json
import math
import socket
import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any

from hermes.core import units
from hermes.core.endpoint import Endpoint
from hermes.core.units import Seconds
from hermes.model import wire
from hermes.model.cancel import Cancel
from hermes.model.errors import ModelError, classify, limit_resets_at
from hermes.model.types import ApiMode, AssistantTurn, ChatRequest, Delta, HttpRequest, Route, TextDelta
from hermes.model.wire._sse import Decoder
from hermes.model.wire.bedrock import converse_events

MAX_ERROR_BODY = 64 * 1024


def complete(route: Route, request: ChatRequest, environ: Mapping[str, str], *,
             on_delta: Callable[[Delta], None] | None = None, cancel: Cancel | None = None,
             stream: bool = True) -> AssistantTurn:
    """Send one chat request and fold its stream into a turn. Raises `ModelError`, or `Cancelled`
    when *cancel* is set while the request is in flight (the connection is cut at once).
    `stream=False` asks for one JSON reply (chat completions only: the probe a stream's 5xx earns)."""
    if route.quirks.transport is not None:
        return _through_transport(route, request, on_delta, cancel or Cancel())
    if not stream and route.api_mode not in (ApiMode.CHAT, ApiMode.BEDROCK):
        raise ValueError("a non-streamed call is built for the chat-completions and Converse wires only")
    accumulator = wire.accumulator(route, request)
    sent = wire.build_request(route, request, stream=stream)
    shown: list[str] = []
    try:
        for event in _post_events(route, sent, environ, cancel or Cancel(), stream=stream):
            for delta in accumulator.feed(event):
                if isinstance(delta, TextDelta):
                    shown.append(delta.text)
                if on_delta is not None:
                    on_delta(delta)
    except ModelError as error:
        # What the reader already has, for the recovery that follows (an error event mid-stream too).
        error.text, error.tools = "".join(shown), accumulator.tool_names()
        raise
    return accumulator.finish_turn()


def _through_transport(route: Route, request: ChatRequest, on_delta: Callable[[Delta], None] | None,
                       cancel: Cancel) -> AssistantTurn:
    """A provider that is code (`Provider.transport`): its chunks folded as a chat-completions stream."""
    from hermes.model.wire import chat

    assert route.quirks.transport is not None
    accumulator = chat.Accumulator()
    shown: list[str] = []
    try:
        for chunk in route.quirks.transport(route, request, cancel):
            for delta in accumulator.feed(chunk):
                if isinstance(delta, TextDelta):
                    shown.append(delta.text)
                if on_delta is not None:
                    on_delta(delta)
    except ModelError as error:
        error.text, error.tools = "".join(shown), accumulator.tool_names()
        raise
    return accumulator.finish_turn()


def _post_events(route: Route, request: HttpRequest, environ: Mapping[str, str],
                 cancel: Cancel, *, stream: bool = True) -> Iterator[dict[str, Any]]:
    data = json.dumps(request.body, ensure_ascii=False).encode()
    headers = {"User-Agent": f"HermesAgent/{route.client_version}", **dict(request.headers)}
    target = Endpoint.parse(request.url)
    if target.host.endswith(".amazonaws.com"):  # the AWS modules load only for AWS
        from hermes.model import _aws

        if _aws.signs(target):  # over the exact bytes and path sent, so here and not in the pure builder
            headers = _aws.authorize(request.method, target.request_url, headers, data, environ,
                                     datetime.datetime.now(datetime.UTC))
    connection = _connect(target, request.timeout.read, environ)
    # The socket as connected: http.client drops `connection.sock` once a closing response is being
    # read (the response holds the socket then), so the cut must not look it up at cancel time.
    held: list[socket.socket] = []
    stage = "connect"
    try:
        with cancel.on_cancel(lambda: _cut(held[0] if held else connection.sock)):
            try:
                connection.request(request.method, _target(target, connection), data, headers)
                stage = "request"
                if connection.sock is not None:
                    held.append(connection.sock)
                cancel.check()  # set between the connect and the hold: nothing would cut the read
                response = connection.getresponse()
                if response.status != 200:
                    raise ModelError(_http_error(response))
                stage = "stream"
                kind = response.getheader("content-type") or ""
                if kind.startswith("application/vnd.amazon.eventstream"):
                    yield from _aws_events(response)
                elif not stream and kind.startswith("application/json"):
                    reply = json.loads(response.read() or b"{}")
                    if route.api_mode is ApiMode.BEDROCK:
                        yield from converse_events(reply)
                    else:
                        yield _checked(_chunk_of(reply))
                else:
                    yield from _sse(response)
            except (OSError, http.client.HTTPException, ModelError) as error:
                cancel.check()
                if isinstance(error, ModelError):
                    raise
                raise ModelError(classify(None, _words(error, stage)), stage=stage) from error
        cancel.check()  # a cut connection can also read as a clean end of stream
    finally:
        connection.close()


def _words(error: BaseException, stage: str) -> str:
    """What the user is told: before an answer began, the words of `main`'s SDKs (`Connection
    error.`, `Request timed out.`); part-way through a stream, the failure as it happened."""
    if stage == "stream":
        return f"{type(error).__name__}: {error}"
    return "Request timed out." if isinstance(error, TimeoutError) else "Connection error."


def _cut(sock: socket.socket | None) -> None:
    """Unblock a read in another thread: shutting the socket down makes its recv return."""
    if sock is not None:
        with contextlib.suppress(OSError):  # already closed by the other side
            sock.shutdown(socket.SHUT_RDWR)


def _http_error(response: http.client.HTTPResponse) -> Any:
    raw = response.read(MAX_ERROR_BODY).decode("utf-8", "replace")
    message, code, parsed = raw, "", None
    try:
        parsed = json.loads(raw)
        error = parsed.get("error")
        message = error.get("message", raw) if isinstance(error, dict) else str(error or raw)
        # The error's own name, as `main` keeps it on a benched key: `code`, else `type`, else a bare
        # string `error` beside them (xAI); a number is not a name.
        holder = error if isinstance(error, dict) else parsed if isinstance(parsed, dict) else {}
        named = holder.get("code") or holder.get("type") or holder.get("error")
        code = named.strip() if isinstance(named, str) else ""
        if error is None and isinstance(aws := parsed.get("message") or parsed.get("Message"), str):
            # AWS names the error in a header and puts only `message` in the body.
            kind = (response.getheader("x-amzn-errortype") or "").partition(":")[0]
            message = f"{kind}: {aws}" if kind else aws
    except (ValueError, AttributeError):
        pass
    headers, now = {name.lower(): value for name, value in response.getheaders()}, units.epoch_seconds(time.time())
    # A 429 names its own window in its body, its `Retry-After` or its words (a 403 only in its words).
    named = {"retry-after": headers["retry-after"]} if "retry-after" in headers and response.status == 429 else {}
    window = limit_resets_at(named, parsed if response.status == 429 else None, message, now) \
        if response.status in (403, 429) else None
    return classify(response.status, message, _retry_after(response.getheader("retry-after"), parsed), code=code,
                    resets_at=limit_resets_at(headers, parsed, message, now), window_at=window)


def _retry_after(header: str | None, body: Any) -> Seconds | None:
    """The provider's own cooldown in seconds: the `Retry-After` header (seconds or an HTTP date),
    else a `retry_after` field in the body (under `error` or at the top). None when absent or not
    in the future: a zero wait would hot-loop the provider."""
    value: float | None = None
    if header:
        try:
            value = float(header)
        except ValueError:
            with contextlib.suppress(TypeError, ValueError, IndexError):
                from email.utils import parsedate_to_datetime

                value = parsedate_to_datetime(header).timestamp() - datetime.datetime.now(datetime.UTC).timestamp()
    if value is None and isinstance(body, dict):
        nested = body.get("error")
        for holder in (nested if isinstance(nested, dict) else {}, body):
            field = holder.get("retry_after")
            if isinstance(field, int | float) and not isinstance(field, bool):
                value = float(field)
                break
    return units.seconds(value) if value is not None and value > 0 and math.isfinite(value) else None


def _sse(response: http.client.HTTPResponse) -> Iterator[dict[str, Any]]:
    """The stream's events; a read failure mid-stream is a timeout-class error, an error event raises."""
    decoder = Decoder()
    while not decoder.done:
        try:
            chunk = response.read1(65536)
        except (OSError, http.client.HTTPException) as error:
            raise ModelError(classify(None, f"stream interrupted: {error}"), stage="stream") from error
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
            raise ModelError(classify(None, f"stream interrupted: {error}"), stage="stream") from error
        if not chunk:
            decoder.close()
            return
        for message in decoder.feed(chunk):
            if (event := _eventstream.bedrock_event(message)) is not None:
                yield _checked(event)


def _chunk_of(reply: Any) -> dict[str, Any]:
    """A whole chat completion as the one stream chunk that carries the same reply."""
    if not isinstance(reply, dict):
        return {}
    choices = []
    for choice in reply.get("choices") or ():
        message = dict(choice.get("message") or {})
        message["tool_calls"] = [{**call, "index": i} for i, call in enumerate(message.get("tool_calls") or ())]
        choices.append({"index": choice.get("index", 0), "delta": message,
                        "finish_reason": choice.get("finish_reason")})
    return {k: v for k, v in (("choices", choices), ("usage", reply.get("usage")), ("error", reply.get("error")))
            if v is not None}


def _checked(event: dict[str, Any]) -> dict[str, Any]:
    """An error event mid-stream raises, classified."""
    if isinstance(event.get("error"), dict):
        error = event["error"]
        code = str(error.get("code") or error.get("type") or "")
        raise ModelError(classify(None, str(error.get("message") or error), code=code))
    return event


def _connect(endpoint: Endpoint, timeout: Seconds, environ: Mapping[str, str]) -> http.client.HTTPConnection:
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
    """The machine's own trust store, as `main` trusts (`agent/ssl_verify.py`: the platform verifier,
    which on Linux is OpenSSL's store), so a root only the OS trusts (a corporate proxy's) verifies.
    certifi's bundle only where the interpreter finds no store at all."""
    import os
    import ssl

    context = ssl.create_default_context()
    paths = ssl.get_default_verify_paths()
    if os.name == "nt" or any(p and os.path.exists(p) for p in (paths.cafile, paths.capath)):
        return context
    try:
        import certifi
    except ImportError:
        return context
    context.load_verify_locations(cafile=certifi.where())
    return context
