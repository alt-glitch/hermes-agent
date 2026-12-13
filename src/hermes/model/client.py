"""HTTP for model calls: one streaming POST, server-sent events (or AWS's event stream) in, classified
errors out. A request to Bedrock is signed here, over the exact bytes it sends.

The transport is httpx, as `main`'s provider SDKs were (httpx underneath, retries off, errors classified by
the caller); server-sent events are httpx-sse's. TLS trusts the machine's store (`core.tls`); proxies (http,
https, socks) come from the caller's environment, never for loopback. This module is loaded through the model
package's lazy table, so httpx is paid at the first model call, not at start-up.
"""

import contextlib
import datetime
import json
import socket
import time
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping
from typing import Any

import httpx
import httpx_sse

from hermes.core import tls, units
from hermes.core.endpoint import Endpoint
from hermes.core.units import EpochSeconds, Seconds
from hermes.model import wire
from hermes.model.cancel import Cancel
from hermes.model.errors import Classified, ModelError, Reason, classify, limit_resets_at, rejected_window, wait_seconds
from hermes.model.repetition import StreamWatch
from hermes.model.types import (
    ApiMode,
    AssistantTurn,
    ChatRequest,
    Delta,
    Finish,
    HttpRequest,
    Minted,
    ReasoningDelta,
    Route,
    TextDelta,
)
from hermes.model.wire import chat
from hermes.model.wire.bedrock import converse_events

MAX_ERROR_BODY = 64 * 1024


def complete(route: Route, request: ChatRequest, environ: Mapping[str, str], *,
             on_delta: Callable[[Delta], None] | None = None, cancel: Cancel | None = None,
             stream: bool = True) -> AssistantTurn:
    """Send one chat request and fold its stream into a turn. Raises `ModelError`, or `Cancelled`
    when *cancel* is set while the request is in flight (the connection is cut at once).
    `stream=False` asks for one JSON reply (chat completions only: the probe a stream's 5xx earns)."""
    cancel = cancel or Cancel()
    if route.quirks.transport is not None:
        chunks = route.quirks.transport(route, request, cancel)
        return _collect(chat.Accumulator(), chunks, on_delta, stream=True)
    if not stream and route.api_mode not in (ApiMode.CHAT, ApiMode.BEDROCK):
        raise ValueError("a non-streamed call is built for the chat-completions and Converse wires only")
    # An inspection or a retry comparison must never activate a plugin. Supply
    # the preparation function only when actually sending the chosen chat route.
    prepare = route.quirks.prepare_messages
    if prepare is None:
        sent = wire.build_request(route, request, stream=stream)
    else:
        if not prepare.accepts(route.provider, route.api_mode, route.endpoint):
            raise ModelError(Classified(Reason.plugin_unavailable, message="Provider changed.", fallback=False))
        timeout = route.timeouts.read if request.timeout is None else request.timeout
        sent = chat.build(route, request, stream=stream, prepare=lambda messages: prepare(messages, cancel, timeout))
        cancel.check()
    events = _post_events(route, sent, environ, cancel, stream=stream)
    return _collect(wire.accumulator(route, request), events, on_delta, stream=stream)


def _collect(accumulator: wire.Accumulator, events: Iterable[Mapping[str, object]],
             on_delta: Callable[[Delta], None] | None, *, stream: bool) -> AssistantTurn:
    visible, reasoning, details = StreamWatch(), StreamWatch(), StreamWatch()
    shown: list[str] = []
    try:
        for event in events:
            for delta in accumulator.feed(event):
                if isinstance(delta, wire.ReasoningParts):
                    # Check both streams independently but only display one copy.
                    looping = stream and (reasoning.feed(delta.plain) or details.feed(delta.details))
                    delta = ReasoningDelta(delta.details or delta.plain)
                else:
                    watch = visible if isinstance(delta, TextDelta) else reasoning
                    looping = stream and watch.feed(delta.text)
                if looping:
                    # Discard the whole reply, including any calls in it. This is
                    # a terminal outcome, so recovery must not retry the stream.
                    return AssistantTurn("", (), Finish.REPETITION)
                if isinstance(delta, TextDelta):
                    shown.append(delta.text)
                if on_delta is not None:
                    on_delta(delta)
    except ModelError as error:
        error.text, error.tools = "".join(shown), accumulator.tool_names()
        raise
    finally:
        if isinstance(events, Generator):
            events.close()
    return accumulator.finish_turn()


def _post_events(route: Route, request: HttpRequest, environ: Mapping[str, str],
                 cancel: Cancel, *, stream: bool = True) -> Iterator[dict[str, Any]]:
    data = json.dumps(request.body, ensure_ascii=False).encode()
    headers = {"User-Agent": f"HermesAgent/{route.client_version}", **dict(request.headers)}
    target = Endpoint.parse(request.url)
    if target.host.endswith(".amazonaws.com"):  # the AWS modules load only for AWS
        try:
            from hermes.model import aws_auth
        except ImportError as error:  # botocore is the `bedrock` extra, as in `main`
            raise ModelError(classify(401, f"Amazon Bedrock needs the bedrock extra ({error.name} is not "
                                           "installed): pip install 'hermes-agent[bedrock]'")) from error

        if aws_auth.signs(target):  # over the exact bytes and path sent, so here and not in the pure builder
            headers = aws_auth.authorize(request.method, target.request_url, headers, data, environ,
                                     datetime.datetime.now(datetime.UTC))
    if route.minted is not None:   # a short-lived OAuth2 token, never a stored key
        headers["Authorization"] = f"Bearer {_mint(route.minted, environ)}"
    proxy = None if target.is_loopback else _proxy_for(target, environ)
    # The sockets this request opened (the proxy's, then the tunnel's TLS), so a cancel from another thread
    # can cut a read that is still waiting for the first byte; httpx shows a socket only with the headers.
    held: list[socket.socket] = []
    stage = ["connect"]

    def trace(name: str, info: Mapping[str, Any]) -> None:
        if name.endswith((".connect_tcp.complete", ".start_tls.complete")):
            with contextlib.suppress(AttributeError):
                held.append(info["return_value"].get_extra_info("socket"))
        elif name.endswith(".send_request_body.complete"):
            stage[0] = "request"

    timeout = httpx.Timeout(request.timeout.read, connect=request.timeout.connect)
    client = httpx.Client(verify=tls.context(environ), proxy=proxy.request_url if proxy else None, trust_env=False,
                          timeout=timeout, follow_redirects=False)
    try:
        with cancel.on_cancel(lambda: _cut(held)):
            try:
                with client.stream(request.method, request.url, content=data, headers=headers,
                                   extensions={"trace": trace}) as response:
                    cancel.check()  # set between the connect and the hold: nothing would cut the read
                    if response.status_code != 200:
                        raise ModelError(_http_error(response, route))
                    stage[0] = "stream"
                    kind = response.headers.get("content-type") or ""
                    if kind.startswith("application/vnd.amazon.eventstream"):
                        yield from _aws_events(response)
                    elif not stream and kind.startswith("application/json"):
                        reply = json.loads(response.read() or b"{}")
                        if route.api_mode is ApiMode.BEDROCK:
                            yield from converse_events(reply)
                        else:
                            yield _checked(_chunk_of(reply))
                    else:
                        yield from events(response)
            except (OSError, httpx.HTTPError, ModelError) as error:
                cancel.check()
                if isinstance(error, ModelError):
                    raise
                raise ModelError(classify(None, _words(error, stage[0])), stage=stage[0]) from error
        cancel.check()  # a cut connection can also read as a clean end of stream
    finally:
        client.close()


def _words(error: BaseException, stage: str) -> str:
    """What the user is told: before an answer began, the words of `main`'s SDKs (`Connection
    error.`, `Request timed out.`); part-way through a stream, the failure as it happened."""
    if stage == "stream":
        return f"{type(error).__name__}: {error}"
    return "Request timed out." if isinstance(error, TimeoutError | httpx.TimeoutException) else "Connection error."


def _cut(sockets: list[socket.socket]) -> None:
    """Unblock a read in another thread: shutting the sockets down makes their recv return."""
    for sock in sockets:
        with contextlib.suppress(OSError):  # already closed by the other side
            sock.shutdown(socket.SHUT_RDWR)


def _http_error(response: httpx.Response, route: Route | None = None) -> Classified:
    body = bytearray()
    for chunk in response.iter_bytes():
        body += chunk
        if len(body) >= MAX_ERROR_BODY:
            break
    raw = bytes(body[:MAX_ERROR_BODY]).decode("utf-8", "replace")
    message, code, parsed = raw, "", None
    try:
        parsed = json.loads(raw)
        error = parsed.get("error")
        message = str(error.get("message") or raw) if isinstance(error, dict) else str(error or raw)
        # The error's own name, as `main` keeps it on a benched key: `code`, else `type`, else a bare
        # string `error` beside them (xAI); a number is not a name.
        holder = error if isinstance(error, dict) else parsed if isinstance(parsed, dict) else {}
        named = holder.get("code") or holder.get("type") or holder.get("error")
        code = named.strip() if isinstance(named, str) else ""
        if error is None and isinstance(aws := parsed.get("message") or parsed.get("Message"), str):
            # AWS names the error in a header and puts only `message` in the body.
            kind = (response.headers.get("x-amzn-errortype") or "").partition(":")[0]
            message = f"{kind}: {aws}" if kind else aws
    except (ValueError, AttributeError):
        pass
    headers, now = {name.lower(): value for name, value in response.headers.items()}, units.epoch_seconds(time.time())
    # A 429 names its own window in its body, its `Retry-After` or its words (a 403 only in its words).
    status = response.status_code
    named = {"retry-after": headers["retry-after"]} if "retry-after" in headers and status == 429 else {}
    window = limit_resets_at(named, parsed if status == 429 else None, message, now) \
        if status in (403, 429) else None
    reset = limit_resets_at(headers, parsed, message, now)
    if status == 402 and code == "usage_window_and_credits_exhausted" and route is not None and (
            route.provider == "nous" or route.endpoint.host == "nousresearch.com"
            or route.endpoint.host.endswith(".nousresearch.com")):
        # The structured refusal wins even when the prose looks like a transient throttle.
        reset = _allowance_reset(headers, now) or reset
        return Classified(Reason.billing, status, _allowance_message(parsed, message), code=code,
                          resets_at=reset, fallback=False, usage_window=True)
    return classify(status, message, _retry_after(headers.get("retry-after"), parsed, now), code=code,
                    resets_at=reset, window_at=window,
                    plan_window=rejected_window(headers) if status == 429 else "")


def _allowance_message(body: object, message: str) -> str:
    if isinstance(body, dict):
        for holder in (body, body.get("error")):
            display = holder.get("display_message") if isinstance(holder, dict) else None
            if isinstance(display, str) and display.strip():
                return display.strip()[:500]
    return message


def _allowance_reset(headers: Mapping[str, str], now: EpochSeconds) -> EpochSeconds | None:
    """A full daily and a full monthly allowance both have to reset before a request can succeed."""
    try:
        gauges = json.loads(headers.get("x-nous-credits-window-gauges", ""))
    except (ValueError, RecursionError):
        return None
    if not isinstance(gauges, list):
        return None
    seen: set[str] = set()
    includes_all = False
    latest: int | None = None
    tier: int | None = None
    for item in gauges:
        if not isinstance(item, dict):
            continue
        key, scope, used = item.get("id"), item.get("scope"), item.get("used_bp")
        if not isinstance(key, str) or not key or key in seen or scope not in ("all", "top_tier"):
            continue
        if type(used) is not int or not 0 <= used <= 10000:
            continue
        seen.add(key)
        ms = item.get("resets_at_ms")
        if type(ms) is not int or not now * 1000 < ms <= (now + 365 * 86400) * 1000:
            ms = 0
        if scope == "all":
            includes_all = True
            if used == 10000:
                latest = max(latest or 0, ms)
        elif tier is None:
            tier = ms if used == 10000 else 0
    if not includes_all:
        return None
    # Only a refusal with no other explanation can be attributed to the top-tier allowance.
    if latest is None and headers.get("x-nous-credits-spend-source") not in ("included", "payg"):
        latest = tier
    return units.epoch_seconds(latest / 1000) if latest else None


def _retry_after(header: str | None, body: object, now: EpochSeconds) -> Seconds | None:
    """The provider's own cooldown in seconds: the `Retry-After` header (seconds or an HTTP date),
    else a `retry_after` field in the body (under `error` or at the top). None when absent or not
    in the future: a zero wait would hot-loop the provider."""
    value = wait_seconds(header, now)
    if value is None and isinstance(body, dict):
        nested = body.get("error")
        if isinstance(nested, dict):
            value = wait_seconds(nested.get("retry_after"), now)
        if value is None:
            value = wait_seconds(body.get("retry_after"), now)
    return value if value else None


class _Stream(httpx_sse.EventSource):
    def _check_content_type(self) -> None:
        """Any declared type: `main`'s SDKs decoded a stream whatever its `Content-Type` said."""


def events(response: httpx.Response) -> Iterator[dict[str, Any]]:
    """The stream's events as JSON objects until `[DONE]`; data that is not a JSON object is skipped
    (keep-alive comments, provider pings). A read failure mid-stream is a timeout-class error; an error
    event raises."""
    try:
        for event in _Stream(response).iter_sse():
            if event.data.strip() == "[DONE]":
                return
            try:
                parsed = json.loads(event.data)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                yield _checked(parsed)
    except (OSError, httpx.TransportError, httpx.DecodingError) as error:
        raise ModelError(classify(None, f"stream interrupted: {error}"), stage="stream") from error


def _aws_events(response: httpx.Response) -> Iterator[dict[str, Any]]:
    """Bedrock's framed stream: Converse events, or the Anthropic events InvokeModel chunks carry."""
    from hermes.model.wire import eventstream

    decoder = eventstream.Decoder()
    try:
        for chunk in response.iter_bytes():
            for message in decoder.feed(chunk):
                if (event := eventstream.bedrock_event(message)) is not None:
                    yield _checked(event)
    except (OSError, httpx.TransportError) as error:
        raise ModelError(classify(None, f"stream interrupted: {error}"), stage="stream") from error
    decoder.close()


def _chunk_of(reply: Any) -> dict[str, Any]:
    """A whole chat completion as the one stream chunk that carries the same reply."""
    if not isinstance(reply, dict):
        return {}
    choices = []
    for choice in reply.get("choices") or ():
        message = dict(choice.get("message") or {})
        message["tool_calls"] = [{**call, "index": i} for i, call in enumerate(message.get("tool_calls") or ())]
        choices.append({"index": choice.get("index", 0), "delta": message, "error": choice.get("error"),
                        "finish_reason": choice.get("finish_reason")})
    return {k: v for k, v in (("choices", choices), ("model", reply.get("model")),
                              ("usage", reply.get("usage")), ("error", reply.get("error")))
            if v is not None}


def _checked(event: dict[str, Any]) -> dict[str, Any]:
    """An error event mid-stream raises, classified."""
    if isinstance(event.get("error"), dict) and any(event["error"].values()):
        error = event["error"]
        code = str(error.get("code") or error.get("type") or "")
        raise ModelError(classify(None, str(error.get("message") or error), code=code))
    return event


def _mint(minted: Minted, environ: Mapping[str, str]) -> str:
    if minted.kind == "vertex":
        from hermes.model import vertex_auth

        try:
            return vertex_auth.token(environ)
        except vertex_auth.VertexUnavailable as error:
            raise ModelError(classify(401, str(error))) from None
    from hermes.model import azure_entra

    try:
        return azure_entra.token(environ, minted.scope)
    except azure_entra.EntraUnavailable as error:
        raise ModelError(classify(401, str(error))) from None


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
