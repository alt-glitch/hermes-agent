"""The one module that speaks MCP, through the `mcp` SDK (main's client since 3c252ae44b; 2.x in 11a9dcf567).

`connect(plan, runtime)` opens one session on the hub's loop and blocks the calling thread until it is
live or failed: the transport (`stdio_client`, `streamable_http_client` or `sse_client`, or a test's
opener), a `ClientSession` with this client's callbacks, the version negotiation main does
(`server/discover`, then the legacy `initialize`), and the first tool list. One task holds the session
open until `Live.close()` or the end of the transport; `Plan.ended` hears about the second.

Failures leave here in this package's own words, which say what `calls` needs to decide a retry:
`Closed(in_flight=...)` (the transport ended; whether the request had left), `Refused(status)` (the
HTTP status the SDK folds into a JSON-RPC error: 401/403 are credentials, 404 a forgotten session),
`RpcError` (the server answered with an error), `TimeoutError`, `MissingCommand`.

TS13: the stdio child carries `HERMES_EXEC_TAG`. The SDK ends the child's process group only when the
leader outlives its stdin; after it is done, every process still carrying the tag is ended here, so
a grandchild of a server that exits on EOF does not survive it.

The SDK is imported inside functions only: nothing here runs before the first server connects.
"""

import concurrent.futures
import contextlib
import errno
import logging
import os
import time
import uuid
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.model import Cancel, Cancelled
from hermes.tools.mcp.client.runtime import Runtime
from hermes.tools.mcp.config import ServerConfig
from hermes.tools.mcp.config import Transport as Kind

if TYPE_CHECKING:
    from types import TracebackType

    import anyio
    from mcp import ClientSession

logger = logging.getLogger(__name__)

MAX_PAGES = 50
MIN_READ_TIMEOUT = 300.0
STDERR_CAP = 2 * 1024 * 1024
_SETTLE_S = 1.0               # how long a failed call waits to learn why its transport ended
_FALLBACK_TO_SSE = frozenset({400, 405, 406, 411})


class Closed(Exception):
    """The transport ended. `in_flight`: the request had been sent, so it may have run."""

    def __init__(self, detail: str, *, in_flight: bool = False) -> None:
        super().__init__(detail)
        self.in_flight = in_flight


class Refused(Exception):
    """An HTTP status other than success. 401/403: the credentials; 404 on a session: the server
    forgot it (a restart). The request did not run."""

    def __init__(self, status: int, detail: str = "") -> None:
        super().__init__(f"HTTP {status}: {detail}" if detail else f"HTTP {status}")
        self.status = status


class RpcError(Exception):
    """The server answered with a JSON-RPC error."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class MissingCommand(OSError):
    """The stdio command is not on the child's PATH."""


@dataclass(frozen=True, slots=True)
class Discovered:
    """What one successful connect learned."""

    tools: tuple[Mapping[str, Any], ...]
    capabilities: Mapping[str, Any]
    instructions: str = ""
    server_info: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Plan:
    """One connect attempt: what to open and who hears from the server."""

    config: ServerConfig
    argv: tuple[str, ...] = ()                 # stdio: the resolved command and its arguments
    env: Mapping[str, str] = field(default_factory=dict)
    cwd: str = "/"
    stderr_log: Path | None = None
    sse: bool = False                          # the legacy HTTP+SSE pair instead of Streamable HTTP
    auth: Any = None                           # an httpx2 `Auth` (the OAuth provider), or None
    elicit: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None     # blocking; None: not offered
    sample: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None     # blocking; None: not offered
    changed: Callable[[], None] = lambda: None                                 # tools/list_changed
    ended: Callable[["Live", BaseException], None] = lambda _l, _e: None      # a live session ended


Opener = Callable[[Plan, "Live"], AbstractAsyncContextManager[tuple[Any, Any]]]
"""Opens the transport for one attempt and yields the SDK's stream pair (`open_transport`, or a test's
in-process server)."""


def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("hermes-agent")
    except PackageNotFoundError:
        return "0"


# --- the session's life on the loop ---------------------------------------------------------------


class Live:
    """A live session. Threads call `request`; the loop owns everything else."""

    def __init__(self, plan: Plan, runtime: Runtime) -> None:
        self.plan, self.runtime = plan, runtime
        self.session: ClientSession | None = None
        self.discovered: Discovered | None = None
        self.closed: BaseException | None = None        # why it ended, once it has
        self.status = 0                                  # the last HTTP refusal of a JSON-RPC message
        self._done: anyio.Event | None = None
        self._ended = concurrent.futures.Future[None]()
        self._task: concurrent.futures.Future[None] | None = None

    def request(self, method: str, params: Mapping[str, Any] | None, *, timeout: float,
                cancel: Cancel | None = None, progress: Callable[[str], None] | None = None) -> Any:
        """The `result` of *method* as plain data. Raises `RpcError`, `Closed`, `Refused`, `TimeoutError`
        or `Cancelled`."""
        session = self.session
        if session is None or self.closed is not None:
            raise Closed(f"MCP server '{self.plan.config.name}' is not connected")
        if self._done is not None and self._done.is_set():
            raise self._dead(Closed(f"MCP server '{self.plan.config.name}' is not connected"))
        began = time.monotonic()
        future = self.runtime.submit(_send(session, method, params, timeout, progress, self))
        try:
            with (cancel or Cancel()).on_cancel(lambda: None if future.cancel() else None):
                return future.result(timeout + 5.0)
        except concurrent.futures.CancelledError:
            raise Cancelled("interrupted") from None
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError(_timed_out(began, timeout)) from None
        except Exception as exc:
            error = self._explain(exc, began, timeout)
            if isinstance(error, Closed) and not error.in_flight:
                raise self._dead(error) from exc
            raise error from exc

    def _dead(self, error: Closed) -> Closed:
        """The transport ended before this request left: the owner drops this session now (its own
        notice comes when the loop has unwound it), so the next `ensure` waits for a fresh one."""
        self.plan.ended(self, error)
        return error

    def _explain(self, exc: BaseException, began: float, timeout: float) -> BaseException:
        from mcp.shared.exceptions import MCPError
        from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT

        if isinstance(exc, MCPError) and exc.code == REQUEST_TIMEOUT:
            return TimeoutError(_timed_out(began, timeout))
        if isinstance(exc, MCPError) and exc.code == CONNECTION_CLOSED:
            with contextlib.suppress(concurrent.futures.TimeoutError):
                self._ended.result(_SETTLE_S)
            cause = self.closed
            if isinstance(cause, Refused) or (isinstance(cause, Closed) and not cause.in_flight):
                return cause
            return Closed(str(cause or exc), in_flight=True)
        return explain(exc, self)

    def close(self, wait: float = 6.0) -> None:
        """End the session and its transport (a stdio server and everything it started)."""
        task = self._task
        if self._done is not None:
            self.runtime.call_soon(self._done.set)
        elif task is not None:
            task.cancel()
        if task is not None:
            with contextlib.suppress(Exception):
                task.result(wait)

    def _finished(self, cause: BaseException) -> None:
        if self.closed is None:
            self.closed = cause
        if not self._ended.done():
            self._ended.set_result(None)


def _timed_out(began: float, timeout: float) -> str:
    return f"MCP call timed out after {time.monotonic() - began:.1f}s (configured timeout: {float(timeout):.1f}s)"


def connect(plan: Plan, runtime: Runtime, opener: Opener | None = None, *, wait: float) -> Live:
    """A live session within *wait* seconds, or the reason there is none."""
    live = Live(plan, runtime)
    ready = concurrent.futures.Future[None]()
    live._task = runtime.submit(_serve(live, opener or open_transport, ready))
    try:
        ready.result(wait)
    except concurrent.futures.TimeoutError:
        live._task.cancel()
        raise TimeoutError(f"MCP server '{plan.config.name}' did not finish connecting within {wait:.0f}s") from None
    return live


async def _serve(live: Live, opener: Opener, ready: concurrent.futures.Future[None]) -> None:
    import anyio
    from mcp import ClientSession

    live._done = anyio.Event()
    plan, cause, told = live.plan, None, False
    try:
        async with contextlib.AsyncExitStack() as stack:
            read, write = await stack.enter_async_context(opener(plan, live))
            session = await stack.enter_async_context(ClientSession(
                _Watched(read, live._done), write, read_timeout_seconds=plan.config.connect_timeout,
                **_callbacks(live)))
            await _negotiate(session, live)
            live.discovered = await _discover(session)
            live.session = session
            if live._done.is_set():  # it ended while answering the handshake: a failed attempt, never live
                raise Closed(f"MCP server '{plan.config.name}': the connection ended")
            if not ready.done():
                ready.set_result(None)
            await live._done.wait()
            cause = live.closed or Closed(f"MCP server '{plan.config.name}': the connection ended", in_flight=True)
            live.closed, told = cause, True
            plan.ended(live, cause)  # before the transport unwinds: the owner stops offering this session now
    except BaseException as exc:  # noqa: BLE001 -- every way out is reported, then cancellation goes on
        cause = explain(exc, live)
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
    finally:
        cause = cause or Closed("the MCP session was closed")
        was_live = ready.done()
        if not ready.done():
            ready.set_exception(cause)
        if live.closed is None:
            live.closed = cause
        if was_live and not told:  # before any caller wakes: a failed caller finds the connection no longer live
            plan.ended(live, cause)
        live._finished(cause)


class _Watched:
    """The transport's read stream, telling the session's owner when it ends (a stdio child exited,
    the SSE stream closed): the SDK fails the requests in flight, this also ends an idle session."""

    def __init__(self, inner: Any, done: "anyio.Event") -> None:
        self._inner, self._done = inner, done

    @property
    def last_context(self) -> Any:
        return getattr(self._inner, "last_context", None)

    async def receive(self) -> Any:
        import anyio

        try:
            return await self._inner.receive()
        except (anyio.EndOfStream, anyio.ClosedResourceError):
            self._done.set()
            raise

    def __aiter__(self) -> "_Watched":
        return self

    async def __anext__(self) -> Any:
        import anyio

        try:
            return await self.receive()
        except anyio.EndOfStream:
            raise StopAsyncIteration from None

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def __aenter__(self) -> "_Watched":
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None, exc_val: BaseException | None,
                        exc_tb: "TracebackType | None") -> None:
        await self.aclose()


async def _negotiate(session: "ClientSession", live: Live) -> None:
    """main's order: `server/discover` (protocol 2026-07-28), then the legacy `initialize` when the
    server does not take it, unless the entry says `protocol: legacy`."""
    if live.plan.config.protocol in ("legacy", "handshake"):
        await session.initialize()
        return
    try:
        await session.discover()
    except Exception as exc:
        if isinstance(explain(exc, live), Refused) and live.status in (401, 403):
            raise
        logger.debug("MCP server '%s': server/discover not taken (%s); using initialize",
                     live.plan.config.name, exc)
        live.status = 0
        await session.initialize()


async def _discover(session: "ClientSession") -> Discovered:
    from mcp import types

    caps = session.server_capabilities
    capabilities = caps.model_dump(by_alias=True, mode="json", exclude_unset=True) if caps is not None else {}
    tools: list[Mapping[str, Any]] = []
    if caps is None or caps.tools is not None:
        cursor: str | None = None
        for _ in range(MAX_PAGES):
            page = await session.list_tools(params=types.PaginatedRequestParams(cursor=cursor) if cursor else None)
            tools += [t.model_dump(by_alias=True, mode="json", exclude_unset=True) for t in page.tools if t.name]
            if not page.next_cursor or page.next_cursor == cursor:
                break
            cursor = page.next_cursor
    info = session.server_info
    return Discovered(tuple(tools), capabilities, session.instructions or "",
                      info.model_dump(by_alias=True, mode="json", exclude_unset=True) if info is not None else {})


def _callbacks(live: Live) -> dict[str, Any]:
    """The `ClientSession` keywords: each capability is offered only when its callback is given."""
    import anyio
    from mcp import types

    plan = live.plan
    out: dict[str, Any] = {"client_info": types.Implementation(name="hermes-agent", version=_version())}

    async def logged(params: types.LoggingMessageNotificationParams) -> None:
        logger.info("MCP server '%s' says: %.500s", plan.config.name, params.data)

    async def notified(message: Any) -> None:
        if isinstance(message, types.ToolListChangedNotification):
            plan.changed()
        elif isinstance(message, Exception):
            logger.debug("MCP server '%s': transport error: %s", plan.config.name, message)

    out["logging_callback"], out["message_handler"] = logged, notified
    if (elicit := plan.elicit) is not None:
        async def elicited(_context: Any, params: Any) -> types.ElicitResult:
            asked = params.model_dump(by_alias=True, mode="json", exclude_unset=True)
            answer = await anyio.to_thread.run_sync(elicit, asked, abandon_on_cancel=True)
            return types.ElicitResult.model_validate(dict(answer))

        out["elicitation_callback"] = elicited
    if (sample := plan.sample) is not None:
        async def sampled(_context: Any, params: Any) -> types.CreateMessageResult | types.ErrorData:
            asked = params.model_dump(by_alias=True, mode="json", exclude_unset=True)
            try:
                answer = await anyio.to_thread.run_sync(sample, asked, abandon_on_cancel=True)
            except RpcError as refusal:
                return types.ErrorData(code=refusal.code, message=refusal.message)
            return types.CreateMessageResult.model_validate(dict(answer))

        out["sampling_callback"] = sampled
    return out


async def _send(session: "ClientSession", method: str, params: Mapping[str, Any] | None, timeout: float,
                progress: Callable[[str], None] | None, live: Live) -> Any:
    from mcp import types

    if live._done is not None and live._done.is_set():
        # The transport ended before this request left (the loop saw the end first): it cannot have run.
        raise Closed(f"MCP server '{live.plan.config.name}' is not connected", in_flight=False)
    p = dict(params or {})
    cursor = types.PaginatedRequestParams(cursor=p["cursor"]) if p.get("cursor") else None
    request: Any
    match method:
        case "tools/call":
            request, kind = types.CallToolRequest(params=types.CallToolRequestParams(
                name=str(p["name"]), arguments=dict(p.get("arguments") or {}))), types.CallToolResult
        case "tools/list":
            return (await session.list_tools(params=cursor)).model_dump(by_alias=True, mode="json", exclude_unset=True)
        case "resources/list":
            request, kind = types.ListResourcesRequest(params=cursor), types.ListResourcesResult
        case "resources/read":
            request, kind = types.ReadResourceRequest(params=types.ReadResourceRequestParams(uri=str(p["uri"]))), \
                types.ReadResourceResult
        case "prompts/list":
            request, kind = types.ListPromptsRequest(params=cursor), types.ListPromptsResult
        case "prompts/get":
            arguments = {str(k): str(v) for k, v in dict(p.get("arguments") or {}).items()}
            request, kind = types.GetPromptRequest(params=types.GetPromptRequestParams(
                name=str(p["name"]), arguments=arguments)), types.GetPromptResult
        case "ping":
            await session.send_ping()
            return {}
        case _:
            raise ValueError(f"not an MCP client request: {method}")
    reported, say = None, progress
    if say is not None:
        async def reported(progress: float, total: float | None, message: str | None) -> None:
            say(message or f"{progress:g}/{f'{total:g}' if total else '?'}")

    result = await session.send_request(request, kind, request_read_timeout_seconds=timeout,
                                        progress_callback=reported)
    return result.model_dump(by_alias=True, mode="json", exclude_unset=True)


# --- failures in this package's words -------------------------------------------------------------


def _leaf(exc: BaseException) -> BaseException:
    """The exception that ended a task group: the first that is not a cancellation."""
    import anyio

    if isinstance(exc, BaseExceptionGroup):
        leaves = [_leaf(e) for e in exc.exceptions]
        cancelled = anyio.get_cancelled_exc_class()
        return next((e for e in leaves if not isinstance(e, cancelled)), leaves[0] if leaves else exc)
    return exc


_SYNTHESIZED = {"Server returned an error response", "Session terminated", "Not Found"}


def explain(exc: BaseException, live: Live | None = None) -> BaseException:
    """*exc* (from the SDK, httpx2 or an opener) as `Closed`, `Refused`, `RpcError`, `TimeoutError` or
    itself."""
    import httpx2
    from mcp.shared.exceptions import MCPError
    from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT
    from pydantic import ValidationError

    from hermes.tools.mcp.client.oauth import SignInNeeded

    exc = _leaf(exc)
    if isinstance(exc, (Closed, Refused, RpcError, TimeoutError, MissingCommand, Cancelled)):
        return exc
    if isinstance(exc, SignInNeeded):
        return Refused(401, str(exc))
    if isinstance(exc, httpx2.HTTPStatusError):
        return Refused(exc.response.status_code, exc.response.reason_phrase)
    if isinstance(exc, (httpx2.ConnectError, httpx2.ConnectTimeout)):
        return Closed(f"could not reach the MCP server: {exc}", in_flight=False)
    if isinstance(exc, httpx2.TransportError):
        return Closed(f"the MCP server connection failed: {exc}", in_flight=True)
    if isinstance(exc, MCPError):
        if exc.code == REQUEST_TIMEOUT:
            return TimeoutError(exc.message)
        if exc.code == CONNECTION_CLOSED:
            return Closed(exc.message, in_flight=True)
        if exc.message in _SYNTHESIZED and live is not None and live.status:
            return Refused(live.status, exc.message)
        return RpcError(exc.code, exc.message)
    if isinstance(exc, ValidationError):
        return RuntimeError(f"the MCP server sent a malformed message: {exc.error_count()} problem(s)")
    return exc


# --- transports -----------------------------------------------------------------------------------


@contextlib.asynccontextmanager
async def open_transport(plan: Plan, live: Live) -> AsyncGenerator[tuple[Any, Any]]:
    """The configured transport's stream pair: the child's stdio, Streamable HTTP or legacy SSE."""
    if plan.config.transport is Kind.STDIO:
        async with _stdio(plan) as streams:
            yield streams
    else:
        async with _http(plan, live) as streams:
            yield streams


@contextlib.asynccontextmanager
async def _stdio(plan: Plan) -> AsyncGenerator[tuple[Any, Any]]:
    import anyio
    from mcp import StdioServerParameters, stdio_client

    from hermes.tools.exec.spawn import TAG_VAR

    tag = uuid.uuid4().hex
    params = StdioServerParameters(command=plan.argv[0], args=list(plan.argv[1:]), env={**plan.env, TAG_VAR: tag},
                                   cwd=plan.cwd, encoding_error_handler="replace")
    errlog = _stderr_log(plan)
    leader = None
    try:
        async with stdio_client(params, errlog=errlog) as streams:
            leader = _leader(tag)
            yield streams
    finally:
        with anyio.CancelScope(shield=True):
            await anyio.to_thread.run_sync(_reap, leader, tag)
        if errlog is not None:
            errlog.close()


def _stderr_log(plan: Plan) -> Any:
    """`logs/mcp-stderr.log`, opened for appending, with one header line naming the server; rotated
    once at 2 MiB. None (the child's stderr goes to ours) when it cannot be opened."""
    path = plan.stderr_log
    if path is None:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > STDERR_CAP:
            path.replace(path.with_suffix(".log.1"))
        handle = path.open("a", encoding="utf-8")
        handle.write(f"[{plan.config.name}] --- started {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        handle.flush()
        return handle
    except OSError:
        logger.debug("could not open %s", path, exc_info=True)
        return None


def _leader(tag: str) -> Any:
    """Our child that carries *tag*: the stdio server the SDK just started (Linux; None elsewhere)."""
    from hermes.core.proc import ProcessId
    from hermes.tools.exec.spawn import TAG_VAR

    needle = f"\0{TAG_VAR}={tag}\0".encode()
    try:
        tasks = os.listdir(f"/proc/{os.getpid()}/task")
    except OSError:
        return None
    for tid in tasks:
        try:
            with open(f"/proc/{os.getpid()}/task/{tid}/children", encoding="ascii") as handle:
                pids = [int(p) for p in handle.read().split()]
        except (OSError, ValueError):
            continue
        for pid in pids:
            try:
                with open(f"/proc/{pid}/environ", "rb") as handle:
                    if needle in b"\0" + handle.read():
                        return ProcessId.read(pid) or ProcessId(pid)
            except OSError:
                continue
    return None


def _reap(leader: Any, tag: str, grace: float = 1.0) -> None:
    """End every process of the server's tree the SDK's close left behind (TS13)."""
    import signal

    from hermes.tools.exec.spawn import _members, _signal

    if leader is None:
        return
    signalled: set[Any] = set()
    until = time.monotonic() + grace
    while live := _members(leader, tag):
        for member in live:
            if member not in signalled:
                _signal(member, signal.SIGTERM)
                signalled.add(member)
        if time.monotonic() >= until:
            break
        time.sleep(0.02)
    for _ in range(200):
        if not (live := _members(leader, tag)):
            return
        for member in live:
            _signal(member, signal.SIGKILL)
        time.sleep(0.01)


@contextlib.asynccontextmanager
async def _http(plan: Plan, live: Live) -> AsyncGenerator[tuple[Any, Any]]:
    import httpx2
    from mcp.client.sse import sse_client
    from mcp.client.streamable_http import streamable_http_client

    cfg = plan.config
    url = cfg.url or ""
    timeout = httpx2.Timeout(min(cfg.connect_timeout, 60.0), read=max(MIN_READ_TIMEOUT, cfg.timeout))

    async def record(response: Any) -> None:
        if response.status_code >= 400 and b'"jsonrpc"' in (response.request.content or b""):
            live.status = response.status_code

    def client(headers: dict[str, str] | None = None, timeout: Any = timeout, auth: Any = None) -> Any:
        return httpx2.AsyncClient(headers={"User-Agent": "hermes-agent", **dict(cfg.headers), **(headers or {})},
                                  timeout=timeout, auth=auth, verify=_tls(cfg), event_hooks={"response": [record]})

    if plan.sse:
        async with sse_client(url, timeout=min(cfg.connect_timeout, 60.0), sse_read_timeout=timeout.read or 300.0,
                              httpx_client_factory=client, auth=plan.auth) as streams:
            yield streams
        return
    async with client(auth=plan.auth) as http, streamable_http_client(url, http_client=http) as streams:
        yield streams


def _tls(cfg: ServerConfig) -> Any:
    """`ssl_verify` as `main` reads it for an MCP server: False turns checks off, a path is that server's CA."""
    if not (cfg.url or "").startswith("https"):
        return True
    from hermes.core import tls

    verify = cfg.ssl_verify
    if verify is False:
        tls.insecure_warning(f"MCP server {cfg.url}")
    return tls.context(os.environ, verify=verify is not False, ca_bundle=verify if isinstance(verify, str) else None,
                       client_cert=cfg.client_cert)


def falls_back_to_sse(exc: BaseException) -> bool:
    """Streamable HTTP refused in a way a legacy SSE server refuses it."""
    return isinstance(exc, Refused) and exc.status in _FALLBACK_TO_SSE


def missing(command: str) -> MissingCommand:
    return MissingCommand(errno.ENOENT, f"missing executable '{command}' (not found on PATH)")
