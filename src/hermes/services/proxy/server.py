"""The local OpenAI-compatible proxy: forwards `/v1/<path>` to the upstream with the user's own bearer
(`main`'s `hermes_cli/proxy/server.py`, on the same aiohttp).

Bodies are never read for meaning, logged or rewritten; the one addition is `sse.DoneWatch`'s
`[DONE]` frame. The client's `Authorization` and the hop-by-hop headers are dropped, the upstream's
own headers (`Bearer.headers`) are added where the client sent none of that name, and a request
body is capped at 10 MB. A 401 or 429 from the upstream is retried once with the bearer the
upstream's `retry` offers.

Who may use it: the proxy spends the user's subscription on whatever reaches it, so a web page in
the user's browser must not be able to drive it (`main` 4b1ff38e51, b7ea7a7759, c30ec25ec7). On a
loopback or named-address bind a request must name this machine (a loopback name or the bound
address) in `Host` (a DNS-rebound name fails), an `Origin` must be this proxy's own (http, same host
and port), and `Sec-Fetch-Site` (which a page cannot forge) must be `none` or `same-origin`. A
wildcard bind (`0.0.0.0`, `::`) is the user's explicit LAN opt-in: any `Host` may reach it, so it
has no origin of its own and refuses every request a page made (any `Origin`, `Sec-Fetch-Site` other
than `none`). Clients that are not browsers send neither header.
"""

import asyncio
import ipaddress
import logging
import signal
from collections.abc import Mapping
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
from aiohttp.typedefs import Handler

from hermes.services.proxy.sse import DONE_FRAME, DoneWatch, is_event_stream
from hermes.services.proxy.upstream import Bearer, Unready, Upstream

logger = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8645
MAX_REQUEST_BYTES = 10_000_000
_HOP_BY_HOP = frozenset({
    "host", "content-length", "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
    "trailers", "transfer-encoding", "upgrade", "authorization",
})
# aiohttp sets the body's own encoding and length on the way back.
_RESPONSE_DROP = _HOP_BY_HOP | {"content-encoding", "content-length"}
_LOOPBACK_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})
_PAGE_FREE_SITES = frozenset({"none", "same-origin"})
_WILDCARD_SITES = frozenset({"none"})
_UPSTREAM = web.AppKey("upstream", Upstream)


def _canonical(host: str) -> str:
    # `localhost.` is `localhost`; `0:0::1` is `::1`. A rebound name stays what it is.
    host = host.lower().rstrip(".")
    try:
        return ipaddress.ip_address(host).compressed
    except ValueError:
        return host


def _authority(text: str) -> tuple[str, int] | None:
    """(host, port) of a `Host` value or an `Origin`'s authority; None when malformed (refused)."""
    if not text or any(c in text for c in "@/\\?# \t"):
        return None
    try:
        parts = urlsplit("//" + text)
        port = parts.port or 80          # an Origin leaves out the default port a Host may name
    except ValueError:
        return None
    return (_canonical(parts.hostname), port) if parts.hostname else None


def _wildcard(bound: str) -> bool:
    try:
        return bound == "" or ipaddress.ip_address(bound).is_unspecified
    except ValueError:
        return False


def refusal(headers: Mapping[str, str], *, wildcard: bool, names: frozenset[str]) -> str | None:
    """Why a request must be refused (`host_not_allowed`, `origin_not_allowed`), or None."""
    target = _authority(headers.get("Host", ""))
    if target is None or (not wildcard and target[0] not in names):
        return "host_not_allowed"
    origin = headers.get("Origin")
    if origin is not None:
        scheme, sep, rest = origin.strip().partition("://")
        if wildcard or not sep or scheme.lower() != "http" or _authority(rest) != target:
            return "origin_not_allowed"
    site = headers.get("Sec-Fetch-Site")
    if site is not None and site.strip().lower() not in (_WILDCARD_SITES if wildcard else _PAGE_FREE_SITES):
        return "origin_not_allowed"
    return None


def _error(status: int, message: str, code: str = "proxy_error") -> web.Response:
    return web.json_response({"error": {"message": message, "type": code, "code": code}}, status=status)


def _kept(headers: Mapping[str, str], drop: frozenset[str]) -> dict[str, str]:
    return {name: value for name, value in headers.items() if name.lower() not in drop}


async def _send(request: web.Request, route: str, body: bytes, bearer: Bearer
                ) -> tuple[aiohttp.ClientSession, aiohttp.ClientResponse] | web.Response:
    url = f"{bearer.base_url.rstrip('/')}{route}"
    if request.query_string:
        url = f"{url}?{request.query_string}"
    headers = _kept(request.headers, _HOP_BY_HOP)
    present = {name.lower() for name in headers}
    headers.update((name, value) for name, value in bearer.headers if name.lower() not in present)
    headers["Authorization"] = f"Bearer {bearer.token.reveal()}"
    session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=300))
    try:
        response = await session.request(request.method, url, data=body or None, headers=headers,
                                         allow_redirects=False)
    except aiohttp.ClientError as error:
        await session.close()
        logger.warning("proxy: upstream connection failed: %s", error)
        return _error(502, f"upstream connection failed: {error}", "upstream_unreachable")
    except TimeoutError:
        await session.close()
        return _error(504, "upstream request timed out", "upstream_timeout")
    except BaseException:
        await session.close()
        raise
    return session, response


async def _relay(request: web.Request, session: aiohttp.ClientSession, upstream: aiohttp.ClientResponse
                 ) -> web.StreamResponse:
    """The upstream's status, headers and body chunk by chunk; `[DONE]` added only after a clean end."""
    response = web.StreamResponse(status=upstream.status, headers=_kept(upstream.headers, _RESPONSE_DROP))
    await response.prepare(request)
    watch = DoneWatch() if is_event_stream(upstream.headers.get("Content-Type")) else None
    try:
        async for chunk in upstream.content.iter_any():
            if watch is not None:
                watch.feed(chunk)
            await response.write(chunk)
        if watch is not None and watch.append_done():
            try:
                await response.write(DONE_FRAME)
            except (ConnectionError, aiohttp.ClientError) as error:   # the client left at the end
                logger.debug("proxy: [DONE] not sent: %s", error)
    except (aiohttp.ClientError, asyncio.CancelledError, OSError) as error:
        if watch is not None:
            watch.interrupted = True
        logger.warning("proxy: streaming interrupted: %s", error)
    finally:
        upstream.release()
        await session.close()
    await response.write_eof()
    return response


def app(upstream: Upstream, bound_host: str = DEFAULT_HOST) -> web.Application:
    """The proxy for *upstream*, bound to *bound_host* (which decides who may use it)."""
    bound = _canonical(bound_host.strip("[]"))
    wildcard = _wildcard(bound)
    names = _LOOPBACK_NAMES | {bound}

    @web.middleware
    async def local_only(request: web.Request, handler: Handler) -> web.StreamResponse:
        # Every request, a path no route serves included.
        if why := refusal(request.headers, wildcard=wildcard, names=names):
            return _error(403, "Request refused: browser requests and foreign Host names are not accepted by "
                          "this proxy.", why)
        return await handler(request)

    async def health(request: web.Request) -> web.Response:
        # Off the loop: the store's lock may be held by a refresh elsewhere (`main` 985b034a51).
        ready = await asyncio.to_thread(upstream.ready)
        return web.json_response({"status": "ok", "upstream": upstream.display, "authenticated": ready})

    async def forward(request: web.Request) -> web.StreamResponse:
        route = "/" + request.match_info.get("tail", "").lstrip("/")
        if route not in upstream.paths:
            allowed = ", ".join(sorted(upstream.paths))
            return _error(404, f"Path /v1{route} is not forwarded by this proxy. Allowed: {allowed}",
                          "path_not_allowed")
        # Every upstream call blocks (locks, refreshes): never on the loop that streams other replies
        # (`main` 5b63c6174b, 8f6df4a82a).
        try:
            bearer = await asyncio.to_thread(upstream.bearer)
        except Unready as error:
            logger.warning("proxy: credential resolution failed: %s", error)
            return _error(401, str(error), "upstream_auth_failed")
        body = await request.read()
        sent = await _send(request, route, body, bearer)
        if isinstance(sent, web.Response):
            return sent
        session, response = sent
        if response.status in (401, 429):
            try:
                again = await asyncio.to_thread(upstream.retry, bearer, response.status)
            except Unready as error:
                logger.warning("proxy: retry credential resolution failed: %s", error)
                again = None
            if again is not None:
                response.release()
                await session.close()
                sent = await _send(request, route, body, again)
                if isinstance(sent, web.Response):
                    return sent
                session, response = sent
        return await _relay(request, session, response)

    application = web.Application(client_max_size=MAX_REQUEST_BYTES, middlewares=[local_only])
    application[_UPSTREAM] = upstream
    application.router.add_get("/health", health)
    application.router.add_route("*", "/v1/{tail:.*}", forward)
    return application


async def serve(upstream: Upstream, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> None:
    """Serve until SIGINT or SIGTERM."""
    runner = web.AppRunner(app(upstream, host), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, host=host, port=port).start()
        logger.info("proxy: listening on http://%s:%d/v1 -> %s", host, port, upstream.display)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(signum, stop.set)
            except NotImplementedError:   # Windows: Ctrl+C arrives as KeyboardInterrupt instead
                break
        await stop.wait()
    finally:
        await runner.cleanup()
