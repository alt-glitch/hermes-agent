"""HTTP for model calls: one streaming POST, server-sent events (or AWS's event stream) in, classified
errors out. A request to Bedrock is signed here, over the exact bytes it sends.

Through `httpx`, the transport `main`'s provider SDKs use, configured as `main` configures it; `httpx`
loads with the first request (~90 ms), never on the way to the prompt. TLS trusts the machine's store
(`core.tls`); proxies come from the caller's environment only, never for loopback.
"""

import contextlib
import datetime
import json
import math
import socket
import time
from collections.abc import Callable, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from hermes.core import units
from hermes.core.endpoint import Endpoint
from hermes.core.units import Seconds
from hermes.model import wire
from hermes.model.cancel import Cancel
from hermes.model.errors import ModelError, classify, limit_resets_at
from hermes.model.types import ApiMode, AssistantTurn, ChatRequest, Delta, HttpRequest, Route, TextDelta
from hermes.model.wire.bedrock import converse_events

if TYPE_CHECKING:
    import httpx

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
    import httpx  # ~90 ms: paid on the way to the first byte, never on the way to the prompt

    data = json.dumps(request.body, ensure_ascii=False).encode()
    headers = {"User-Agent": f"HermesAgent/{route.client_version}", **dict(request.headers)}
    target = Endpoint.parse(request.url)
    if target.host.endswith(".amazonaws.com"):  # the AWS modules load only for AWS
        from hermes.model import aws_auth

        if aws_auth.signs(target):  # over the exact bytes and path sent, so here and not in the pure builder
            headers = aws_auth.authorize(request.method, target.request_url, headers, data, environ,
                                         datetime.datetime.now(datetime.UTC))
    # The socket as connected, for the cut: httpcore reports each stream it opens through the `trace`
    # extension, before the request is written, so a cancel while waiting for the reply's headers cuts too.
    held: list[socket.socket] = []

    def trace(name: str, info: Mapping[str, Any]) -> None:
        opened = info.get("return_value") if name.endswith((".connect_tcp.complete", ".start_tls.complete")) else None
        if opened is not None and isinstance(sock := opened.get_extra_info("socket"), socket.socket):
            held.append(sock)

    stage = "connect"
    try:
        with cancel.on_cancel(lambda: _cut(held[-1] if held else None)), _client(target, request, environ) as client:
            try:
                with client.stream(request.method, request.url, content=data, headers=headers,
                                   extensions={"trace": trace}) as response:
                    stage = "request"
                    cancel.check()  # set before any socket was held: nothing would have cut the wait
                    if response.status_code != 200:
                        raise ModelError(_http_error(response))
                    stage = "stream"
                    kind = response.headers.get("content-type", "")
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
            except (httpx.TransportError, httpx.StreamError, OSError, ModelError) as error:
                cancel.check()
                if isinstance(error, ModelError):
                    raise
                raise ModelError(classify(None, _words(error, stage)), stage=stage) from error
        cancel.check()  # a cut connection can also read as a clean end of stream
    finally:
        held.clear()


def _words(error: BaseException, stage: str) -> str:
    """What the user is told: before an answer began, the words of `main`'s SDKs (`Connection
    error.`, `Request timed out.`); part-way through a stream, the failure as it happened."""
    if stage == "stream":
        return f"{type(error).__name__}: {error}"
    import httpx

    timed_out = isinstance(error, TimeoutError | httpx.TimeoutException)
    return "Request timed out." if timed_out else "Connection error."


def _cut(sock: socket.socket | None) -> None:
    """Unblock a read in another thread: shutting the socket down makes its recv return."""
    if sock is not None:
        with contextlib.suppress(OSError):  # already closed by the other side
            sock.shutdown(socket.SHUT_RDWR)


def _http_error(response: httpx.Response) -> Any:
    raw = _head(response).decode("utf-8", "replace")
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
            kind = response.headers.get("x-amzn-errortype", "").partition(":")[0]
            message = f"{kind}: {aws}" if kind else aws
    except (ValueError, AttributeError):
        pass
    headers, now = {name.lower(): value for name, value in response.headers.items()}, units.epoch_seconds(time.time())
    # A 429 names its own window in its body, its `Retry-After` or its words (a 403 only in its words).
    named = {"retry-after": headers["retry-after"]} if "retry-after" in headers and response.status_code == 429 else {}
    window = limit_resets_at(named, parsed if response.status_code == 429 else None, message, now) \
        if response.status_code in (403, 429) else None
    return classify(response.status_code, message, _retry_after(response.headers.get("retry-after"), parsed), code=code,
                    resets_at=limit_resets_at(headers, parsed, message, now), window_at=window)


def _head(response: httpx.Response) -> bytes:
    """At most `MAX_ERROR_BODY` bytes of an error reply's body: a proxy's endless page is not read whole."""
    body = bytearray()
    for chunk in response.iter_bytes():
        body += chunk
        if len(body) >= MAX_ERROR_BODY:
            break
    return bytes(body[:MAX_ERROR_BODY])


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


def _client(target: Endpoint, request: HttpRequest, environ: Mapping[str, str]) -> httpx.Client:
    """One client for one call, configured as `main` configures the SDKs' (`agent/process_bootstrap.py`
    `build_keepalive_http_client`): the proxy from the environment only (never for loopback), the machine's
    trust store, a read timeout per request."""
    import httpx

    from hermes.core import tls

    proxy = None if target.is_loopback else _proxy_for(target, environ)
    timeout = request.timeout
    return httpx.Client(verify=tls.context(environ), proxy=proxy, trust_env=False,
                        timeout=httpx.Timeout(connect=timeout.connect, read=timeout.read, write=timeout.connect,
                                              pool=timeout.connect))


def _sse(response: httpx.Response) -> Iterator[dict[str, Any]]:
    """The stream's events (`httpx-sse`); `[DONE]` ends it, data that is not a JSON object is skipped
    (keep-alive comments, provider pings), an error event raises, a read failure mid-stream is a
    timeout-class error."""
    import httpx
    from httpx_sse import EventSource

    if "text/event-stream" not in response.headers.get("content-type", ""):
        # `main`'s SDKs read any streamed body as events; httpx-sse wants the header to say so.
        response.headers["content-type"] = "text/event-stream"
    try:
        for event in EventSource(response).iter_sse():
            if event.data.strip() == "[DONE]":
                return
            try:
                parsed = json.loads(event.data)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                yield _checked(parsed)
    except (httpx.TransportError, httpx.StreamError, OSError) as error:
        raise ModelError(classify(None, f"stream interrupted: {error}"), stage="stream") from error


def _aws_events(response: httpx.Response) -> Iterator[dict[str, Any]]:
    """Bedrock's framed stream: Converse events, or the Anthropic events InvokeModel chunks carry."""
    import httpx

    from hermes.model.wire import eventstream

    decoder = eventstream.Decoder()
    try:
        for chunk in response.iter_raw(65536):
            for message in decoder.feed(chunk):
                if (event := eventstream.bedrock_event(message)) is not None:
                    yield _checked(event)
    except (httpx.TransportError, httpx.StreamError, OSError) as error:
        raise ModelError(classify(None, f"stream interrupted: {error}"), stage="stream") from error
    decoder.close()


def _proxy_for(endpoint: Endpoint, environ: Mapping[str, str]) -> str | None:
    """The proxy URL the environment names for *endpoint* (`HTTPS_PROXY`/`HTTP_PROXY`, else `ALL_PROXY`, any
    case), unless `NO_PROXY` names its host; as `main` normalizes it (`utils/env.normalize_proxy_url`):
    `socks://` is `socks5://`, a bare `host:port` is `http://host:port`."""
    lowered = {key.lower(): value for key, value in environ.items() if key.lower().endswith("_proxy")}
    raw = (lowered.get(f"{endpoint.scheme}_proxy") or lowered.get("all_proxy") or "").strip()
    if not raw:
        return None
    for entry in (lowered.get("no_proxy") or "").split(","):
        entry = entry.strip().lstrip(".").lower()
        if entry == "*" or (entry and (endpoint.host == entry or endpoint.host.endswith("." + entry))):
            return None
    if raw.lower().startswith("socks://"):
        return "socks5://" + raw[len("socks://"):]
    return raw if "://" in raw else f"http://{raw}"
