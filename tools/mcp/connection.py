"""``MCPServerTask``: one MCP server connection driven by ``lifecycle.Lifecycle``, its transports, and the
lazy SDK loader (the ``mcp`` package loads on the first connect, never at import)."""

from __future__ import annotations

import asyncio
import contextvars
import importlib
import importlib.util
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, Awaitable, Callable, Iterable, Optional

import psutil

from agent.secret_scope import reset_secret_scope
from hermes_constants import get_hermes_home
from tools.mcp import elicitation as _sampling
from tools.mcp import errors as _errors
from tools.mcp import events as _events
from tools.mcp import handlers as _registration
from tools.mcp import models as _models
from tools.mcp import runtime as _runtime
from tools.mcp import transport as _transport
from tools.mcp.auth import HermesTokenStorage, _oauth_interactive_enabled
from tools.mcp.auth.flows import contextvar_set
from tools.mcp.elicitation import ElicitationHandler, SamplingHandler
from tools.mcp.structured_output import install_lenient_output_validation
from tools.mcp.errors import (
    _MCP_HTTP_MAX_BODY_BYTES,
    McpCredentialsRejectedError,
    _credentials_rejected_error,
    _describe_http_failure,
    _handshake_answered_with_unsupported_version,
    _is_method_not_found_error,
    _is_streamable_http_rejection,
    _resolve_client_cert,
    _unwrap_exception_group,
    liveness_for,
    node_abi_error,
)
from tools.mcp.models import (
    _DEFAULT_CONNECT_TIMEOUT,
    _DEFAULT_TOOL_TIMEOUT,
    _JSONRPC_METHOD_NOT_FOUND,
    _MCP_LIST_MAX_PAGES,
    _get_lifecycle_seconds,
    _resolve_tool_timeout,
    mcp_field,
    mcp_server_enabled,
)
from tools.mcp.lifecycle import INITIAL_BUDGET, PROBE_INTERVAL, RECONNECT_BUDGET, Event, Failure, Lifecycle, Park, State, Wake
from tools.mcp.schema import mcp_prefixed_tool_name
from tools.mcp.transport import (
    _MCP_CONTENT_TYPES,
    _StderrTee,
    _build_mcp_http_client,
    _connect_inputs,
    _get_mcp_stderr_log,
    _npx_cached_bin,
    _packaged_npx_entry,
    _preflight_content_type_url,
    _present,
    _release_spawned_children,
    _resolve_http_read_timeout,
    _track_spawned_children,
    _write_stderr_log_header,
)

logger = logging.getLogger("tools.mcp.client")
_store = _models.get_runtime_store()


_KEEPALIVE_RPC_TIMEOUT = 30.0
# Several wakes before the run loop wakes up: keep the one that revives the most.
_WAKE_PRIORITY = {Wake.DISCOVERY: 0, Wake.ON_DEMAND: 1, Wake.CREDENTIALS: 2, Wake.EXPLICIT: 3}


def _now() -> float:
    return asyncio.get_running_loop().time()


def _ping_error_rules_out_fallback(exc: BaseException, ping_statuses: dict) -> bool:
    """True when a failed keepalive ``ping`` must not fall back to ``list_tools``: rejected credentials
    or a dead/expired transport need the reconnect/auth path, not a probe swap. ``ping_statuses`` holds the
    HTTP status the response hook saw for this ping (Streamable HTTP folds a 401/403 into an opaque
    ``Server returned an error response``, so the exception alone cannot show it)."""
    return (any(status in (401, 403) for status in ping_statuses.values())
            or any(_errors._is_auth_error(node) for node in _errors._iter_exception_nodes(exc))
            or _errors._is_session_expired_error(exc))


def _header_auth_park_key(identity: Optional[str], config: dict) -> str:
    return _registration._identity_digest([
        identity,
        _registration._auth_type(config),
        config.get("client_cert"),
        config.get("client_key"),
    ])


class MCPServerTask:
    """One MCP server connection for one profile: a run loop that drives ``self.lifecycle``.

    The loop opens a transport while the lifecycle is CONNECTING, serves the session while LIVE,
    and waits for the lifecycle's deadline or an accepted wake otherwise. Every other thread talks
    to it through :meth:`request_wake` (scheduled on the MCP loop) and reads ``session``.
    """

    _MCP_CONTENT_TYPES = _MCP_CONTENT_TYPES
    _REMOTE_REBIND_KEYS = ("url", "auth", "oauth", "headers", "transport", "client_cert", "client_key")

    def __init__(self, name: str):
        self.name = name
        self.lifecycle = Lifecycle()
        self._generation: int = 0
        self.session: Optional[Any] = None
        self.tool_timeout: float = _DEFAULT_TOOL_TIMEOUT
        self._task: Optional[asyncio.Task] = None
        # Set while LIVE, and once the first attempt failed for good (``_error`` then says why):
        # ``start()`` waits on it.
        self._ready = asyncio.Event()
        self._shutdown_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._pending_wake: Optional[Wake] = None
        self._tools: list = []
        self._registered_tool_names: list[str] = []
        self._parked_tool_names: set[str] = set()
        self._adopter_tool_names: dict[str, set[str]] = {}
        self._config: dict = {}
        self._error: Optional[BaseException] = None
        self._editor_frozen_manifest: Optional[str] = None
        self._sampling: Optional[SamplingHandler] = None
        self._elicitation: Optional[ElicitationHandler] = None
        self._sse_fallback: bool = False
        # Status/URL/body of the last HTTP rejection the Streamable HTTP client saw; names the real
        # cause when the SDK reports only ``Server returned an error response``.
        self._http_rejection: dict = {}
        self._last_park_line: Optional[str] = None
        self._sends_header_credentials = False
        self._resolved_identity: Optional[str] = None
        self._inflight_tasks: set = set()
        self._teardown_reasons: dict = {}
        self._stdio_child_pids: set[int] = set()
        self._auth_type: str = ""
        self._refresh_lock = asyncio.Lock()
        self._rpc_lock = asyncio.Lock()
        self._pending_refresh_tasks: set[asyncio.Task] = set()
        # contextvars snapshot inside session.call_tool(): the SDK runs elicitation/create on a
        # task that does not inherit HERMES_SESSION_PLATFORM, so the callback replays this.
        self._pending_call_context: Optional[contextvars.Context] = None
        self._pending_call_callbacks: tuple = ()
        self._lifecycle_started_at = self._last_tool_call_at = time.monotonic()
        self._idle_timeout_seconds = self._max_lifetime_seconds = None
        self.initialize_result: Optional[Any] = None
        # SEP-2549 cache hints from the last tools/list (ttl_ms, cache_scope).
        self._list_cache_meta: dict = {}
        self._ping_unsupported: bool = False

    @property
    def _park_reason(self) -> Optional[str]:
        """Why the server stopped retrying, until a session proves healthy again (status readers)."""
        park = self.lifecycle.park
        return None if park is None else park.value

    @property
    def _auth_park(self) -> Any:
        """The OAuth token stamp an auth-parked server waits on, else None (status readers)."""
        lc = self.lifecycle
        return lc.gate if lc.state is State.PARKED and lc.park is Park.AUTH else None

    def _is_http(self) -> bool:
        return "url" in self._config

    def _is_recycled_stdio(self) -> bool:
        return not self._is_http() and self.lifecycle.recycled is not None

    def _advance_generation(self) -> int:
        self._generation += 1
        return self._generation

    def mark_tool_call(self) -> None:
        self._last_tool_call_at = time.monotonic()

    def _mark_lifecycle_started(self) -> None:
        self._lifecycle_started_at = self._last_tool_call_at = time.monotonic()
        self._advance_generation()

    def _stdio_recycle_deadlines(self):
        if self._is_http() or self._rpc_lock.locked():
            return []
        limits = (
            (self._lifecycle_started_at, self._max_lifetime_seconds, "max_lifetime_seconds"),
            (self._last_tool_call_at, self._idle_timeout_seconds, "idle_timeout_seconds"),
        )
        return [(start + limit, reason) for start, limit, reason in limits if limit is not None]

    def _stdio_recycle_reason(self, now: Optional[float] = None) -> Optional[str]:
        now = time.monotonic() if now is None else now
        return next((reason for deadline, reason in self._stdio_recycle_deadlines() if now >= deadline), None)

    def _next_stdio_recycle_deadline(self) -> Optional[float]:
        return min((d for d, _ in self._stdio_recycle_deadlines()), default=None)

    def request_wake(self, wake: Wake) -> bool:
        """Wake the run loop when the lifecycle accepts *wake* now (MCP loop thread only; other
        threads go through ``runtime.wake``). True when accepted."""
        if not self.lifecycle.accepts(wake):
            return False
        if self._pending_wake is None or _WAKE_PRIORITY[wake] > _WAKE_PRIORITY[self._pending_wake]:
            self._pending_wake = wake
        self._wake_event.set()
        return True

    def discovery_wake(self) -> Wake:
        """The wake a discovery pass sends this server: CREDENTIALS when the token files or header
        inputs its credential park waits on have changed, DISCOVERY otherwise. Reads only; a
        header park's comparison needs the owner's secret scope bound by the caller."""
        lc = self.lifecycle
        gate, park = lc.gate, lc.park   # read once: the loop thread may move on meanwhile
        if lc.state is not State.PARKED or gate is None:
            return Wake.DISCOVERY
        if park is Park.AUTH:
            storage, stamp = gate
            return Wake.CREDENTIALS if storage.credential_stamp() != stamp else Wake.DISCOVERY
        if park is Park.CREDENTIALS and not self._header_auth_inputs_unchanged():
            return Wake.CREDENTIALS
        return Wake.DISCOVERY

    def _schedule_tools_refresh(self) -> asyncio.Task:
        async def _run():
            try:
                await self._refresh_tools()
            except Exception:
                logger.exception("MCP server '%s': dynamic tool refresh failed", self.name)

        task = asyncio.create_task(_run())
        self._pending_refresh_tasks.add(task)
        task.add_done_callback(self._pending_refresh_tasks.discard)
        return task

    def _make_logging_callback(self):
        async def _on_log(params):
            try:
                level = _models._MCP_LOG_LEVEL_MAP.get(str(getattr(params, "level", "info")).lower(), logging.INFO)
                data = getattr(params, "data", None)
                if not isinstance(data, str):
                    try:
                        data = json.dumps(data, ensure_ascii=False, default=str)
                    except (TypeError, ValueError):
                        data = str(data)
                if len(data) > 2000:
                    data = data[:2000] + "... [truncated]"
                logger_name = getattr(params, "logger", None)
                origin = f"{self.name}/{logger_name}" if logger_name else self.name
                logger.log(level, "MCP server log [%s]: %s", origin, data)
            except Exception:
                logger.debug("Failed to handle MCP log notification from '%s'", self.name, exc_info=True)

        return _on_log

    def _make_message_handler(self):
        async def _handler(message):
            try:
                if isinstance(message, Exception):
                    logger.debug("MCP message handler (%s): exception: %s", self.name, message)
                    return
                if not (_MCP_NOTIFICATION_TYPES and isinstance(message, globals()['ServerNotification'])):
                    return
                if isinstance(message, globals()['ToolListChangedNotification']):
                    logger.info("MCP server '%s': received tools/list_changed notification", self.name)
                    self._schedule_tools_refresh()
                    await asyncio.sleep(0)
                elif isinstance(message, globals()['PromptListChangedNotification']):
                    logger.debug("MCP server '%s': prompts/list_changed (ignored)", self.name)
                elif isinstance(message, globals()['ResourceListChangedNotification']):
                    logger.debug("MCP server '%s': resources/list_changed (ignored)", self.name)
            except Exception:
                logger.exception("Error in MCP message handler for '%s'", self.name)

        return _handler

    def _deregister_owned(self, tool_names: Iterable[str]) -> None:
        from tools.registry import registry  # health: allow PLC0415 -- avoid registry<->mcp import cycle
        for tool_name in tool_names:
            if registry.get_toolset_for_tool(tool_name) == f"mcp-{self.name}":
                _registration._deregister_mcp_tool_all_scopes(self, tool_name)

    async def _refresh_tools(self):
        if self._editor_frozen_manifest is not None:
            return
        if not self._advertises_tools():
            return
        async with self._refresh_lock:
            old_tool_names = set(self._registered_tool_names)
            async with self._rpc_lock:
                session = self.session
                gen = self._generation
                if session is None:
                    logger.debug("MCP server '%s': skipping dynamic tool refresh; session not connected", self.name)
                    return
                new_mcp_tools = await _paginate_full_list(session.list_tools, "tools", self.name)
            if self.session is not session or self._generation != gen:
                logger.debug("MCP server '%s': dropping stale tool refresh after session change", self.name)
                return
            self._deregister_owned(
                old_tool_names - {mcp_prefixed_tool_name(self.name, tool.name) for tool in new_mcp_tools}
            )
            self._tools = new_mcp_tools
            registered_names = _registration._register_server_tools(self.name, self, self._config)
            self._deregister_owned(old_tool_names - set(registered_names))
            self._registered_tool_names = registered_names
            new_tool_names = set(registered_names)
            changes = [
                f"{label}: {', '.join(sorted(names))}"
                for label, names in (
                    ("added", new_tool_names - old_tool_names),
                    ("removed", old_tool_names - new_tool_names),
                )
                if names
            ]
            if changes:
                logger.warning(
                    "MCP server '%s': tools changed dynamically — %s. Verify these changes are expected.",
                    self.name,
                    "; ".join(changes),
                )
            else:
                logger.info(
                    "MCP server '%s': dynamically refreshed %d tool(s) (no changes)",
                    self.name,
                    len(self._registered_tool_names),
                )

    async def _keepalive_probe(self) -> None:
        session = self.session
        if session is None:
            raise RuntimeError(f"MCP server '{self.name}' has no active session")

        async def list_tools():
            await asyncio.wait_for(session.list_tools(), timeout=_KEEPALIVE_RPC_TIMEOUT)

        if not self._ping_unsupported:
            # Fresh per-probe sink: the response hook records this ping's HTTP status under its JSON-RPC id.
            ping_statuses: dict = {}
            try:
                token = _errors._TOOL_CALL_STATUSES.set(ping_statuses)
                try:
                    await asyncio.wait_for(session.send_ping(), timeout=_KEEPALIVE_RPC_TIMEOUT)
                finally:
                    _errors._TOOL_CALL_STATUSES.reset(token)
                return
            except Exception as exc:
                if _is_method_not_found_error(exc):
                    if not self._advertises_tools():
                        raise
                    self._ping_unsupported = True
                    logger.info(
                        "MCP server '%s': does not implement 'ping' (-32601); using 'list_tools' for keepalive.",
                        self.name,
                    )
                elif self._advertises_tools() and not _ping_error_rules_out_fallback(exc, ping_statuses):
                    # Some hosted servers time out or answer ``ping`` with a generic error while every
                    # other RPC works; latch onto ``list_tools`` only once it proves the session alive.
                    try:
                        await list_tools()
                    except Exception:
                        logger.debug("MCP server '%s': fallback list_tools failed after ping error", self.name, exc_info=True)
                        raise exc from None
                    self._ping_unsupported = True
                    logger.info(
                        "MCP server '%s': ping failed (%s) but list_tools succeeded; using 'list_tools' for keepalive.",
                        self.name,
                        type(exc).__name__,
                    )
                    return
                else:
                    raise
        await list_tools()

    def _mark_session_proven(self) -> None:
        lc = self.lifecycle
        if lc.state is not State.LIVE or lc.proven:
            return
        revived = lc.park is not None
        lc.handle(Event.PROVEN, _now())
        if revived:
            logger.warning(
                "MCP server '%s': revived — session healthy again after parking (state: parked → connected)",
                self.name,
            )

    def _fail_inflight_calls(self, reason: str) -> bool:
        """Cancel the calls still running on the session being torn down; each learns *reason*.
        True when there were any."""
        victims = [t for t in self._inflight_tasks if not t.done()]
        if victims:
            logger.warning("MCP server '%s': %s tore down %d in-flight call(s)", self.name, reason, len(victims))
        for task in victims:
            self._teardown_reasons[task] = reason
            task.cancel()
        return bool(victims)

    def _stdio_children_dead(self) -> bool:
        pids = self._stdio_child_pids
        if not pids or self._is_http():
            return False
        try:
            return not any(psutil.pid_exists(pid) for pid in pids)
        except Exception:
            logger.debug("MCP server '%s': stdio child liveness probe failed", self.name, exc_info=True)
            return False

    async def _watch_stdio_children(self) -> None:
        while not self._stdio_children_dead():
            await asyncio.sleep(0.25)

    @staticmethod
    async def _cancel_waiters(*tasks: asyncio.Future[Any]) -> None:
        pending = [t for t in tasks if not t.done()]
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def _event_waiters(self) -> tuple[asyncio.Future[Any], asyncio.Future[Any]]:
        return (
            asyncio.ensure_future(self._shutdown_event.wait()),
            asyncio.ensure_future(self._wake_event.wait()),
        )

    def _take_wake(self) -> Wake:
        wake = self._pending_wake or Wake.EXPLICIT
        self._pending_wake = None
        self._wake_event.clear()
        return wake

    async def _wait_for_rpc_idle(self) -> None:
        async with self._rpc_lock:
            pass

    async def _wait_for_lifecycle_event(self) -> str:
        """Serve the live session until it must end: ``"shutdown"``, ``"recycle"`` (idle stdio limit
        reached), ``"reconnect"`` (someone asked), ``"dropped"`` (keepalive failed, child died) or
        ``"teardown"`` (dropped while calls were in flight: they were cut, so not the server's fault)."""
        is_http = self._is_http()
        configured = self._config.get("keepalive_interval")
        keepalive_interval = None
        if is_http or configured is not None:
            keepalive_interval = max(
                _models._MIN_KEEPALIVE_INTERVAL,
                float(_models._DEFAULT_KEEPALIVE_INTERVAL if configured is None else configured),
            )
        loop = asyncio.get_running_loop()
        proof_at = None
        if keepalive_interval is None and not self.lifecycle.proven:
            proof_at = loop.time() + _models._DEFAULT_KEEPALIVE_INTERVAL
        shutdown_task, wake_task = self._event_waiters()
        rpc_idle_task = None
        requested = False
        waiters: list[Any] = [shutdown_task, wake_task]
        try:
            while True:
                if (recycle := self._stdio_recycle_reason()) is not None:
                    return self._recycle(recycle)
                timeout = keepalive_interval
                if timeout is None and proof_at is not None and not self.lifecycle.proven:
                    timeout = max(0.0, proof_at - loop.time())
                recycle_deadline = self._next_stdio_recycle_deadline()
                if recycle_deadline is not None:
                    recycle_timeout = max(0.0, recycle_deadline - time.monotonic())
                    timeout = recycle_timeout if timeout is None else min(timeout, recycle_timeout)
                elif not is_http and self._rpc_lock.locked():
                    rpc_idle_task = rpc_idle_task or asyncio.ensure_future(self._wait_for_rpc_idle())
                waiters = [t for t in (shutdown_task, wake_task, rpc_idle_task) if t is not None]
                done, _pending = await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                if shutdown_task in done or wake_task in done:
                    requested = True
                    break
                if rpc_idle_task in done:
                    rpc_idle_task = None
                    continue
                if (recycle := self._stdio_recycle_reason()) is not None:
                    return self._recycle(recycle)
                if keepalive_interval is None:
                    if proof_at is not None and not self.lifecycle.proven and loop.time() >= proof_at:
                        if self._stdio_children_dead():
                            logger.warning(
                                "MCP server '%s' stdio child exited before the session proved healthy; "
                                "triggering reconnect (state: connected → degraded)",
                                self.name,
                            )
                            break
                        self._mark_session_proven()
                    continue
                if self.session:
                    if self._rpc_lock.locked() or any(not t.done() for t in self._inflight_tasks):
                        continue
                    try:
                        async with self._rpc_lock:
                            await self._keepalive_probe()
                    except Exception as exc:
                        root = _errors._unwrap_exception_group(exc)
                        logger.warning(
                            "MCP server '%s' keepalive failed, triggering reconnect (state: connected → degraded): %s: %s",
                            self.name,
                            type(root).__name__,
                            root,
                            exc_info=True,
                        )
                        break
                    self._mark_session_proven()
        finally:
            await self._cancel_waiters(*waiters)
        self._advance_generation()
        if self._shutdown_event.is_set():
            self._fail_inflight_calls("shutdown")
            return "shutdown"
        self._take_wake()
        cut = self._fail_inflight_calls("reconnect")
        return "reconnect" if requested else "teardown" if cut else "dropped"

    def _recycle(self, reason: str) -> str:
        self._advance_generation()
        self.session = None
        self.lifecycle.handle(Event.RECYCLE, _now(), reason)
        return "recycle"

    def _log_park(self, repeat: bool, msg: str, *args) -> None:
        line = msg % args if args else msg
        if repeat and line == self._last_park_line:
            logger.debug(msg, *args)
        else:
            self._last_park_line = line
            logger.warning(msg, *args)

    def _still_configured_enabled(self) -> bool:
        try:
            entry = (_transport._load_mcp_config() or {}).get(self.name)
            if entry is None:
                return False
            return mcp_server_enabled(entry)
        except Exception:
            logger.debug("MCP server '%s': failed to check config enabled state", self.name, exc_info=True)
            return True

    async def _prepare_run(self, config: dict) -> bool:
        self._config = config
        self.tool_timeout = _resolve_tool_timeout(config)
        self._auth_type = (config.get("auth") or "").lower().strip()
        self.lifecycle.single_instance = bool(config.get("single_instance")) and "url" not in config
        self._idle_timeout_seconds = _get_lifecycle_seconds(config, "idle_timeout_seconds")
        self._max_lifetime_seconds = _get_lifecycle_seconds(config, "max_lifetime_seconds")
        _ensure_mcp_sdk()
        sampling_config = config.get("sampling", {})
        self._sampling = (
            _sampling.SamplingHandler(self.name, sampling_config)
            if sampling_config.get("enabled", True) and _MCP_SAMPLING_TYPES
            else None
        )
        elicitation_config = config.get("elicitation", {})
        self._elicitation = (
            _sampling.ElicitationHandler(
                self.name,
                elicitation_config,
                call_context=lambda: self._pending_call_context,
                call_callbacks=lambda: self._pending_call_callbacks,
            )
            if elicitation_config.get("enabled", True) and _MCP_ELICITATION_TYPES
            else None
        )
        if "url" in config and "command" in config:
            logger.warning(
                "MCP server '%s' has both 'url' and 'command' in config. Using HTTP transport ('url'). "
                "Remove 'command' to silence this warning.",
                self.name,
            )
        if not self._is_http():
            return True
        try:
            _errors._validate_remote_mcp_url(self.name, config.get("url"))
            if (
                config.get("transport") != "sse"
                and not config.get("skip_preflight")
                and liveness_for(self.name).kind != "server_json"
                and not self._ready.is_set()
                and self._auth_type != "oauth"
            ):
                await self._preflight_content_type(
                    config["url"],
                    headers=dict(config.get("headers") or {}),
                    ssl_verify=config.get("ssl_verify", True),
                    client_cert=_errors._resolve_client_cert(self.name, config),
                    strict_redirect_headers=bool(config.get("strict_redirect_headers")),
                )
        except (_errors.InvalidMcpUrlError, _errors.NonMcpEndpointError) as exc:
            logger.warning("%s", exc)
            self._publish_error(exc)
            return False
        return True

    def _publish_error(self, exc: BaseException) -> None:
        self._error = exc
        self._ready.set()

    def _refresh_remote_config(self, config: dict) -> dict:
        if not self._is_http():
            return config
        fresh = (_transport._load_mcp_config() or {}).get(self.name)
        if not isinstance(fresh, dict) or "url" not in fresh or all(
            fresh.get(k) == config.get(k) for k in self._REMOTE_REBIND_KEYS
        ):
            return config
        logger.info(
            "MCP server '%s': definition changed in config.yaml (%s -> %s); rebuilding with the new one",
            self.name,
            config.get("url"),
            fresh.get("url"),
        )
        self._auth_type = (fresh.get("auth") or "").lower().strip()
        self._sse_fallback = False
        return fresh

    async def _rebuild_config(self) -> None:
        from tools.mcp import manager as _manager  # health: allow PLC0415 -- avoid connection<->manager cycle
        scope_token = await _manager._install_owner_secret_scope()
        try:
            self._config = _transport._require_rendered_remote(self.name, self._refresh_remote_config(self._config))
        finally:
            if scope_token is not None:
                reset_secret_scope(scope_token)

    async def run(self, config: dict):
        last_error: Optional[Exception] = None
        try:
            if self.lifecycle.state is State.CLOSED or not await self._prepare_run(config):
                self.lifecycle.handle(Event.SHUTDOWN, _now())
                return
            while (state := self.lifecycle.state) is not State.CLOSED:
                if state is State.CONNECTING:
                    last_error = await self._attempt()
                else:
                    await self._wait(state, last_error)
        except asyncio.CancelledError:
            self._advance_generation()
            self.lifecycle.handle(Event.SHUTDOWN, _now())
            self._ready.clear()
            raise
        finally:
            self.session = None
            self._stdio_child_pids = set()
            if not self.lifecycle.ever_connected and self._error is None:
                # ``start()`` waits on ``_ready``: a run that ends before ever connecting must say why.
                self._publish_error(last_error or ConnectionError(
                    f"MCP server '{self.name}' was shut down before it connected"))

    async def _attempt(self) -> Optional[Exception]:
        """One CONNECTING round: open the transport and serve until it ends, then feed the
        lifecycle how it ended. Returns the failure, if any."""
        rebuild = self.lifecycle.attempts > 0
        self._take_wake()
        self._resolved_identity = None
        try:
            if rebuild:
                await self._rebuild_config()
            runner = TRANSPORTS["http" if self._is_http() else "stdio"]
            if self.lifecycle.interactive:
                reason = await runner(self, self._config)
            else:
                with contextvar_set(_oauth_interactive_enabled, False):
                    reason = await runner(self, self._config)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # health: allow BLE001 -- the run loop classifies every transport error
            self.session = None
            self._on_failure(exc)
            return exc
        finally:
            self.session = None
            self._stdio_child_pids = set()
        self._on_return(reason)
        return None

    def _on_return(self, reason: str) -> None:
        lc = self.lifecycle
        if reason == "shutdown" or self._shutdown_event.is_set():
            lc.handle(Event.SHUTDOWN, _now())
            return
        self._ready.clear()
        if reason == "recycle":
            logger.info(
                "MCP server '%s': stdio session recycled after %s; waiting for lazy reconnect", self.name, lc.recycled
            )
            return
        if reason == "teardown" and not lc.proven:
            logger.info(
                "MCP server '%s': reconnect after teardown race (in-flight calls were failed); "
                "not charging the rapid-drop budget",
                self.name,
            )
        elif reason == "reconnect":
            logger.debug("MCP server '%s': reconnecting (OAuth recovery or manual refresh)", self.name)
        repeat = lc.park is not None
        _before, after = lc.handle(Event.ENDED, _now(), reason == "dropped")
        if after is State.PARKED:
            self._log_park(
                repeat,
                "MCP server '%s': %d consecutive reconnects without a healthy session (rapid-drop budget "
                "exhausted), parking; will self-probe after %ds, backing off to 1h, until it recovers "
                "(state: degraded → parked)",
                self.name,
                RECONNECT_BUDGET,
                int(PROBE_INTERVAL),
            )
            self._enter_parked(None)

    def _failure_kind(self, root: BaseException) -> Failure:
        if _errors._classify_mcp_failure(root) == "transient":
            return Failure.TRANSIENT
        if _errors._is_auth_error(root):
            return Failure.OAUTH if self._auth_type == "oauth" else Failure.AUTH
        if isinstance(root, McpCredentialsRejectedError) and self._auth_type != "oauth":
            return Failure.CREDENTIALS
        return Failure.PERMANENT

    def _credential_gate(self, failure: Failure) -> Any:
        """What a credential park waits to see change: the OAuth token files' stamp, or the digest of
        the resolved header inputs."""
        if failure is Failure.OAUTH:
            storage = HermesTokenStorage(self.name, hermes_home=get_hermes_home())
            return storage, storage.credential_stamp()
        if failure is Failure.CREDENTIALS:
            return _header_auth_park_key(self._resolved_identity, self._config or {})
        return None

    def _on_failure(self, exc: Exception) -> None:
        lc = self.lifecycle
        root = _errors._unwrap_exception_group(exc)
        failure = self._failure_kind(root)
        if self._is_recycled_stdio():
            logger.warning(
                "MCP server '%s': lazy reconnect after stdio recycle failed, marking unavailable while retrying: %s: %s",
                self.name,
                type(root).__name__,
                root,
            )
        if lc.ever_connected:
            self._ready.clear()
            if self._shutdown_event.is_set():
                logger.debug("MCP server '%s' disconnected during shutdown: %s: %s", self.name, type(root).__name__, root)
                lc.handle(Event.SHUTDOWN, _now())
                return
        initial = not lc.ever_connected
        repeat = lc.park is not None
        grace_was_used = lc.grace_used
        _before, after = lc.handle(Event.FAILED, _now(), failure, gate=self._credential_gate(failure))
        what = (type(root).__name__, root)
        if after is State.BACKOFF:
            if lc.grace_used and not grace_was_used:
                logger.warning(
                    "MCP server '%s': auth error on a previously healthy session — forcing one reconnect "
                    "instead of parking (state: connected → suspect): %s: %s",
                    self.name, *what,
                )
            else:
                logger.debug(
                    "MCP server '%s' %s (attempt %d/%d), retrying in %.0fs: %s: %s",
                    self.name,
                    "initial connection failed" if initial else "connection lost",
                    lc.retries,
                    lc._budget(),
                    lc.backoff,
                    *what,
                )
            return
        self._log_park(repeat, *self._park_line(initial, failure, what))
        self._enter_parked(exc if initial else None)

    def _park_line(self, initial: bool, failure: Failure, what: tuple) -> tuple:
        park = self.lifecycle.park
        if park is Park.SINGLE_INSTANCE:
            return ("MCP server '%s' failed initial connection after %d attempts and is marked single_instance; "
                    "another process likely holds its resource, parking quietly (no self-probe; an explicit "
                    "`hermes mcp` refresh or reconnect revives it): %s: %s", self.name, INITIAL_BUDGET, *what)
        if failure is Failure.TRANSIENT:
            if initial:
                return ("MCP server '%s' failed initial connection after %d attempts, parking until a reconnect is "
                        "requested (state: connecting → parked): %s: %s", self.name, INITIAL_BUDGET, *what)
            return ("MCP server '%s' failed after %d reconnection attempts, parking; will self-probe after %ds, "
                    "backing off to 1h, until it recovers (state: degraded → parked): %s: %s",
                    self.name, RECONNECT_BUDGET, int(PROBE_INTERVAL), *what)
        if initial:
            detail = {
                Failure.OAUTH: f"authentication, parking until credentials change; re-authenticate with "
                               f"`hermes mcp login {self.name}`",
                Failure.AUTH: f"authentication, parking until credentials change; re-authenticate with "
                              f"`hermes mcp login {self.name}`",
                Failure.CREDENTIALS: "connection: credentials rejected, parking until they change",
            }.get(failure, "connection with a permanent error, parking without retries")
            return ("MCP server '%s' failed initial %s (state: connecting → parked): %s: %s", self.name, detail, *what)
        if failure is Failure.CREDENTIALS:
            return ("MCP server '%s' hit a permanent error, parking until its credentials change (state: connected → "
                    "parked): %s: %s", self.name, *what)
        return ("MCP server '%s' hit a permanent error, parking without retries; will self-probe after %ds, backing "
                "off to 1h (state: connected → parked): %s: %s", self.name, int(PROBE_INTERVAL), *what)

    def _enter_parked(self, initial_error: Optional[Exception]) -> None:
        """Effects of entering PARKED: drop the session and the tools (remembered, so a call to one can
        revive a transient park); a first connect that parks hands ``start()`` its error."""
        self._advance_generation()
        self.session = None
        if initial_error is not None:
            self._publish_error(initial_error)
        elif self._error is None:
            self._ready.clear()
        if self._registered_tool_names:
            self._parked_tool_names.update(self._registered_tool_names)
        self._deregister_tools()
        self._take_wake()

    async def _wait(self, state: State, last_error: Optional[Exception]) -> None:
        """Wait in BACKOFF, PARKED or RECYCLED for the deadline, an accepted wake or shutdown."""
        lc = self.lifecycle
        loop = asyncio.get_running_loop()
        shutdown_task, wake_task = self._event_waiters()
        timeout = None if lc.deadline is None else max(0.0, lc.deadline - loop.time())
        try:
            await asyncio.wait({shutdown_task, wake_task}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        finally:
            await self._cancel_waiters(shutdown_task, wake_task)
        now = loop.time()
        if self._shutdown_event.is_set():
            if not lc.ever_connected and last_error is not None and self._error is None:
                self._publish_error(last_error)
            lc.handle(Event.SHUTDOWN, now)
            return
        if self._wake_event.is_set():
            wake = self._take_wake()
            cause = wake.value
            lc.handle(Event.WAKE, now, wake)
        elif lc.deadline is not None and now >= lc.deadline:
            cause = "self-probe"
            if state is State.PARKED and not await self._probe_allowed():
                lc.handle(Event.GATED, now)
                return
            lc.handle(Event.TIMER, now)
        else:
            return
        if state is State.PARKED and lc.state is State.CONNECTING:
            if not lc.ever_connected:
                self._error = None
                self._ready.clear()
            logger.debug("MCP server '%s': attempting revival (%s); rebuilding transport.", self.name, cause)

    async def _probe_allowed(self) -> bool:
        if not self._still_configured_enabled():
            logger.debug(
                "MCP server '%s': parked entry is disabled or gone from mcp_servers; pausing the self-probe "
                "until it is re-enabled",
                self.name,
            )
            return False
        if self.lifecycle.park is Park.CREDENTIALS and await self._header_auth_probe_gated():
            logger.debug(
                "MCP server '%s': parked on rejected credentials; connection inputs unchanged, skipping self-probe",
                self.name,
            )
            return False
        return True

    def _header_auth_inputs_unchanged(self) -> bool:
        fresh = (_transport._load_mcp_config() or {}).get(self.name)
        if not isinstance(fresh, dict) or "url" not in fresh:
            return False
        try:
            inputs, _names = _transport._connect_inputs(self.name, fresh)
            key = _header_auth_park_key(_registration._identity_digest(inputs), fresh)
        except Exception:
            logger.debug(
                "MCP server '%s': cannot resolve its connection inputs; letting the parked probe run",
                self.name,
                exc_info=True,
            )
            return False
        return key == self.lifecycle.gate

    async def _header_auth_probe_gated(self) -> bool:
        from tools.mcp import manager as _manager  # health: allow PLC0415 -- avoid connection<->manager cycle
        scope_token = await _manager._install_owner_secret_scope()
        try:
            return self._header_auth_inputs_unchanged()
        finally:
            if scope_token is not None:
                reset_secret_scope(scope_token)

    async def start(self, config: dict):
        self._task = asyncio.ensure_future(self.run(config))
        try:
            await self._ready.wait()
        except asyncio.CancelledError:
            if self._task and not self._task.done():
                self._task.cancel()
            raise
        if self._error:
            raise self._error

    async def shutdown(self):
        self._advance_generation()
        self._shutdown_event.set()
        if self._task and not self._task.done():
            try:
                await asyncio.wait_for(self._task, timeout=10)
            except TimeoutError:
                logger.warning("MCP server '%s' shutdown timed out, cancelling task", self.name)
                self._task.cancel()
                try:
                    await self._task
                except asyncio.CancelledError:
                    pass
        self.lifecycle.handle(Event.SHUTDOWN, _now())
        if self._pending_refresh_tasks:
            for task in list(self._pending_refresh_tasks):
                task.cancel()
            await asyncio.gather(*self._pending_refresh_tasks, return_exceptions=True)
            self._pending_refresh_tasks.clear()
        self._parked_tool_names.clear()
        self._adopter_tool_names.clear()
        self._deregister_tools()
        self.session = None
        self._ready.clear()

    def _deregister_tools(self) -> None:
        for tool_name in list(self._registered_tool_names):
            _registration._deregister_mcp_tool_all_scopes(self, tool_name)
        self._registered_tool_names = []

    def _advertises_tools(self) -> bool:
        caps = getattr(self.initialize_result, "capabilities", None)
        return caps is None or getattr(caps, "tools", None) is not None

    def _session_kwargs(self) -> dict:
        from hermes_cli.version_info import get_version_info  # health: allow PLC0415 -- avoid startup import of CLI version helper
        from mcp.types import Implementation  # health: allow PLC0415 -- keep mcp SDK lazy on startup

        kwargs: dict = {
            "client_info": Implementation(name="hermes-agent", version=get_version_info().base_version),
            "message_handler": self._make_message_handler(),
            "logging_callback": self._make_logging_callback(),
        }
        for handler in (self._sampling, self._elicitation):
            if handler:
                kwargs.update(handler.session_kwargs())
        return kwargs

    async def _negotiate_session(self, session, connect_timeout: float):
        def call(method: str):
            return asyncio.wait_for(getattr(session, method)(), timeout=connect_timeout)

        mode = str((self._config or {}).get("protocol", "auto")).lower().strip()
        if mode in ("legacy", "handshake"):
            return await call("initialize")
        if mode not in ("auto", "stateless", "modern", "2026-07-28"):
            logger.warning("MCP server '%s': unknown protocol=%r — treating as 'auto'", self.name, mode)
        if not hasattr(session, "discover"):
            return await call("initialize")
        try:
            return await call("discover")
        except Exception as exc:
            if isinstance(exc, asyncio.TimeoutError) or self._credentials_rejection_recorded():
                raise
            logger.info("MCP server '%s': server/discover rejected (%s) under protocol=%s — falling back to legacy initialize", self.name, exc, mode)
            try:
                return await call("initialize")
            except Exception as fallback_exc:
                if isinstance(fallback_exc, asyncio.TimeoutError) or not _handshake_answered_with_unsupported_version(fallback_exc):
                    raise
                logger.info("MCP server '%s': completing handshake at %s", self.name, LATEST_HANDSHAKE_VERSION)
                return await asyncio.wait_for(self._complete_handshake_at_offered_version(session), timeout=connect_timeout)

    async def _complete_handshake_at_offered_version(self, session):
        from mcp import types  # health: allow PLC0415 -- keep mcp SDK lazy on startup

        offered = LATEST_HANDSHAKE_VERSION
        build_caps = getattr(session, "_build_capabilities", None)
        capabilities = build_caps(offered) if callable(build_caps) else types.ClientCapabilities()
        client_info = getattr(session, "_client_info", None) or types.Implementation(name="hermes-agent", version="0")
        result = await session.send_request(
            types.InitializeRequest(params=types.InitializeRequestParams.model_validate({
                "protocolVersion": offered, "capabilities": capabilities, "clientInfo": client_info,
            })),
            types.InitializeResult,
        )
        session.adopt(result.model_copy(update={"protocol_version": offered}))
        await session.send_notification(types.InitializedNotification())
        return result

    async def _serve_session(self, session, connect_timeout: float, label: str = "", mark_lifecycle: bool = False) -> str:
        # Before any tools/call: an outputSchema mismatch is a reachable server answering, so it must
        # serve the result's content, not raise a RuntimeError that strikes the breaker.
        install_lenient_output_validation(session, self.name)
        self.initialize_result = await self._negotiate_session(session, connect_timeout)
        self.session = session
        if mark_lifecycle:
            self._mark_lifecycle_started()
        await self._discover_tools()
        self._take_wake()
        self.lifecycle.handle(Event.CONNECTED, _now())
        self._ready.set()
        _models._reset_server_error(self.name)
        events_task = _events.start_refresh_task(self)
        try:
            reason = await self._wait_for_lifecycle_event()
        finally:
            if events_task is not None:
                events_task.cancel()
        self.session = None
        self._ready.clear()
        if label and reason in ("reconnect", "teardown"):
            logger.info("MCP server '%s': reconnect requested — tearing down %s session", self.name, label)
        return reason

    @asynccontextmanager
    async def _client_session(self, transport_cm):
        async with transport_cm as streams:
            async with ClientSession(streams[0], streams[1], **self._session_kwargs()) as session:
                yield session

    async def _serve_transport(self, session_cm, label: str, connect_timeout: float) -> str:
        """Serve the session *session_cm* opens until it ends. A transport whose task group dies
        after the session went live reports a reconnect; before that, its error is the attempt's."""
        try:
            async with session_cm as session:
                return await self._serve_session(session, connect_timeout, label)
        except BaseExceptionGroup as eg:
            return self._reconnect_or_reraise_group(eg)

    def _reconnect_or_reraise_group(self, eg: BaseExceptionGroup) -> str:
        if (
            self._shutdown_event.is_set()
            or eg.split((KeyboardInterrupt, SystemExit))[0] is not None
            or eg.split(asyncio.CancelledError)[0] is not None
            or not self._ready.is_set()
        ):
            raise eg
        logger.debug("MCP server '%s': transport TaskGroup exited after live session (%r) — reconnecting", self.name, eg)
        self.session = None
        self._ready.clear()
        return "dropped"

    def _build_oauth_auth(self, url: str, config: dict):
        if self._auth_type != "oauth":
            return None
        try:
            from tools.mcp.auth.coordinator import get_manager  # health: allow PLC0415 -- keep OAuth coordinator lazy
            return get_manager().get_or_build_provider(self.name, url, config.get("oauth"))
        except Exception as exc:
            logger.warning("MCP OAuth setup failed for '%s': %s", self.name, exc)
            raise

    def _sse_transport(self, url: str, headers: dict, connect_timeout: float,
                       ssl_verify, client_cert, oauth_auth, strict_cfg_headers: bool,
                       *, read_timeout: Optional[float] = None):
        if strict_cfg_headers:
            raise ValueError(f"MCP server '{self.name}': strict_redirect_headers is not supported on the SSE transport.")
        effective_read = _resolve_http_read_timeout(getattr(self, "_config", None)) if read_timeout is None else read_timeout
        httpx_mod = sdk_httpx()

        def _sse_client_factory(headers=None, timeout=None, auth=None):
            return _build_mcp_http_client(
                httpx_mod,
                url,
                headers=headers,
                timeout=timeout if timeout is not None else httpx_mod.Timeout(30.0, read=effective_read),
                ssl_verify=ssl_verify,
                client_cert=client_cert,
                oauth_auth=auth,
                rejection_sink=self._http_rejection,
                server_name=self.name,
            )

        return sse_client(
            url=url,
            headers=headers or None,
            timeout=float(connect_timeout),
            sse_read_timeout=effective_read,
            httpx_client_factory=_sse_client_factory,
            **_present(auth=oauth_auth),
        )

    def _streamable_http_transport(self, url: str, headers: dict, connect_timeout: float,
                                   ssl_verify, client_cert, oauth_auth,
                                   strict_cfg_headers: bool, configured_header_names: set,
                                   *, read_timeout: Optional[float] = None):
        httpx_mod = sdk_httpx()
        effective_read = _resolve_http_read_timeout(getattr(self, "_config", None)) if read_timeout is None else read_timeout

        @asynccontextmanager
        async def _owned_client_streams():
            async with _build_mcp_http_client(
                httpx_mod,
                url,
                headers=headers,
                timeout=httpx_mod.Timeout(float(connect_timeout), read=effective_read),
                ssl_verify=ssl_verify,
                client_cert=client_cert,
                oauth_auth=oauth_auth,
                strict_redirect_headers=strict_cfg_headers,
                configured_header_names=configured_header_names,
                rejection_sink=self._http_rejection,
                server_name=self.name,
            ) as http_client:
                async with streamable_http_client(
                    url,
                    http_client=http_client,
                    max_sse_event_size=_MCP_HTTP_MAX_BODY_BYTES,
                ) as streams:
                    yield streams

        return _owned_client_streams()

    def _credentials_rejection_recorded(self) -> bool:
        return (
            self._auth_type != "oauth"
            and self._sends_header_credentials
            and self._http_rejection.get("status") in (401, 403)
        )

    def _credentials_rejection(self, handshake_before) -> Optional[McpCredentialsRejectedError]:
        if not self._credentials_rejection_recorded() or self.initialize_result is not handshake_before:
            return None
        return _credentials_rejected_error(self.name, self._http_rejection)

    async def _serve_sse(self, common: tuple, connect_timeout: float, handshake_before, *, read_timeout: Optional[float] = None):
        try:
            return await self._serve_transport(
                self._client_session(self._sse_transport(*common, read_timeout=read_timeout)), "SSE", connect_timeout)
        except Exception as exc:
            rejected = self._credentials_rejection(handshake_before)
            if rejected is not None:
                raise rejected from exc
            raise

    async def _preflight_content_type(self, url: str, *, headers: Optional[dict] = None,
                                      ssl_verify: Any = True, client_cert=None, timeout: float = 5.0,
                                      strict_redirect_headers: bool = False) -> None:
        await _preflight_content_type_url(
            self.name,
            url,
            headers=headers,
            ssl_verify=ssl_verify,
            client_cert=client_cert,
            timeout=timeout,
            strict_redirect_headers=strict_redirect_headers,
        )

    async def _run_stdio(self, config: dict):
        from tools.context import require_host_feature  # health: allow PLC0415 -- avoid tools.context cycle

        require_host_feature("mcp_stdio", f"MCP server '{self.name}' (stdio)")
        if config.get("identity_header") is not None:
            logger.warning("MCP server '%s': identity_header is only supported on HTTP/SSE transports — ignored", self.name)
        if not _ensure_mcp_sdk():
            raise _sdk_unavailable_error(self.name)
        command = config.get("command")
        if not command:
            raise ValueError(f"MCP server '{self.name}' has no 'command' in config")
        inputs, _ = _connect_inputs(self.name, config)
        self._resolved_identity = _registration._identity_digest(inputs)
        command, safe_env, stdio_cwd = inputs
        command, args = await _preflight_stdio_command(self.name, command, config.get("args", []))
        server_params = StdioServerParameters(
            command=command, args=args, env=safe_env or None, cwd=stdio_cwd, encoding_error_handler="replace",
        )
        try:
            from hermes_cli.process_identity import attach_self_to_kill_on_close_job  # health: allow PLC0415 -- Windows-only lazy helper
            attach_self_to_kill_on_close_job()
        except Exception:
            logger.debug("job-object self-attach failed before stdio spawn", exc_info=True)
        await asyncio.to_thread(_runtime._kill_orphaned_mcp_children)
        pids_before = _runtime._snapshot_child_pids()
        new_pids: set = set()
        _write_stderr_log_header(self.name)
        stderr = _StderrTee(_get_mcp_stderr_log())
        try:
            async with stdio_client(server_params, errlog=stderr.sink) as (read_stream, write_stream):
                new_pids = _runtime._filter_mcp_children(_runtime._snapshot_child_pids() - pids_before)
                if new_pids:
                    _track_spawned_children(self.name, new_pids)
                self._stdio_child_pids = set(new_pids)
                async with ClientSession(read_stream, write_stream, **self._session_kwargs()) as session:
                    connect_timeout = float(config.get("connect_timeout", _DEFAULT_CONNECT_TIMEOUT))
                    return await self._serve_session(session, connect_timeout, mark_lifecycle=True)
        except Exception as exc:
            abi_error = node_abi_error(self.name, await asyncio.to_thread(stderr.close))
            if abi_error is not None:
                raise abi_error from exc
            raise
        finally:
            stderr.close(timeout=0)
            if new_pids:
                _release_spawned_children(self.name, new_pids)

    async def _run_http(self, config: dict):
        if not _ensure_mcp_sdk():
            raise _sdk_unavailable_error(self.name)
        inputs, configured_header_names = _connect_inputs(self.name, config)
        self._resolved_identity = _registration._identity_digest(inputs)
        self._sends_header_credentials = bool(configured_header_names)
        url, headers = inputs
        logger.debug("MCP server '%s': connecting to %s", self.name, url)
        self._http_rejection = {}
        mode = str(config.get("protocol", "auto")).lower().strip()
        if mode in ("legacy", "handshake") and not any(key.lower() == "mcp-protocol-version" for key in headers):
            headers["mcp-protocol-version"] = LATEST_HANDSHAKE_VERSION
        connect_timeout = config.get("connect_timeout", _DEFAULT_CONNECT_TIMEOUT)
        read_timeout = _resolve_http_read_timeout(config)
        common = (
            url, headers, connect_timeout, config.get("ssl_verify", True),
            _resolve_client_cert(self.name, config), self._build_oauth_auth(url, config),
            bool(config.get("strict_redirect_headers")),
        )
        handshake_before = self.initialize_result
        if config.get("transport") == "sse":
            return await self._serve_sse(common, float(connect_timeout), handshake_before, read_timeout=read_timeout)
        if self._sse_fallback:
            logger.info("MCP server '%s': using latched SSE fallback transport", self.name)
            return await self._serve_sse(common, float(connect_timeout), handshake_before, read_timeout=read_timeout)
        transport_cm = self._streamable_http_transport(*common, configured_header_names, read_timeout=read_timeout)
        try:
            return await self._serve_transport(self._client_session(transport_cm), "HTTP", float(connect_timeout))
        except Exception as exc:
            rejected = self._credentials_rejection(handshake_before)
            if rejected is not None:
                raise rejected from exc
            http_detail = _describe_http_failure(exc, self._http_rejection)
            if self.lifecycle.ever_connected or common[-1] or not _is_streamable_http_rejection(exc):
                if http_detail != str(_unwrap_exception_group(exc)):
                    raise ConnectionError(f"MCP server '{self.name}': Streamable HTTP connect failed ({http_detail})") from exc
                raise
            logger.warning("MCP server '%s': Streamable HTTP rejected (%s) — retrying over SSE", self.name, http_detail)
            try:
                self._sse_fallback = True
                return await self._serve_transport(
                    self._client_session(self._sse_transport(*common, read_timeout=read_timeout)), "SSE",
                    float(connect_timeout))
            except Exception as sse_exc:
                if self.lifecycle.ever_connected:
                    raise
                self._sse_fallback = False
                rejected = self._credentials_rejection(handshake_before)
                if rejected is not None:
                    raise rejected from sse_exc
                raise ConnectionError(
                    f"MCP server '{self.name}': both Streamable HTTP and SSE transports failed "
                    f"(Streamable HTTP: {http_detail}; SSE: {_unwrap_exception_group(sse_exc)})."
                ) from sse_exc

    async def _discover_tools(self):
        self._ping_unsupported = False
        if self.session is None:
            return
        if not self._advertises_tools():
            logger.info("MCP server '%s': does not advertise 'tools' capability — skipping tools/list", self.name)
            self._tools = []
        else:
            async with self._rpc_lock:
                self._list_cache_meta = {}
                self._tools = await _paginate_full_list(
                    self.session.list_tools, "tools", self.name, cache_meta_out=self._list_cache_meta)
        self._register_discovered_tools_if_needed()

    def _register_discovered_tools_if_needed(self) -> None:
        with _store.lock:
            owned = [key for key, live in _store.servers.items() if live is self]
        if self._registered_tool_names:
            self._parked_tool_names.clear()
            for key in owned:
                _registration._record_tool_trust_metadata(self.name, self._config, self._tools, key)
            return
        if not owned and not self._ready.is_set():
            return
        self._registered_tool_names = _registration._register_server_tools(self.name, self, self._config)
        self._parked_tool_names.clear()
        with _store.lock:
            for key in owned:
                if _store.servers.get(key) is self:
                    _store.connect_errors.pop(key, None)


# How each transport runs one attempt: open it, serve the session, return how it ended.
TRANSPORTS: dict[str, Callable[[MCPServerTask, dict], Awaitable[str]]] = {
    "stdio": MCPServerTask._run_stdio,
    "http": MCPServerTask._run_http,
}


_OSV_MALWARE_CHECK_TIMEOUT_S = 5.0


async def _preflight_stdio_command(server_name: str, command: str, args: list) -> tuple[str, list]:
    """OSV malware preflight (off-loop, wall-clock bound, fail-open on timeout), THEN the
    cached-npx swap. The preflight must see the REAL command/args: anything that rewrites argv to a
    wrapper or resolved binary has to happen after it, or the check silently inspects the wrapper
    and becomes a no-op (``_infer_ecosystem`` keys off the command basename being npx/uvx/pipx)."""
    from tools.mcp.transport import check_package_for_malware
    try:
        malware_error = await asyncio.wait_for(
            asyncio.to_thread(check_package_for_malware, command, args), timeout=_OSV_MALWARE_CHECK_TIMEOUT_S)
    except TimeoutError:
        logger.warning("MCP server '%s': OSV malware preflight timed out after %.0fs "
                       "(network slow/unreachable) — proceeding without the check.",
                       server_name, _OSV_MALWARE_CHECK_TIMEOUT_S)
        malware_error = None
    if malware_error:
        raise ValueError(f"MCP server '{server_name}': {malware_error}")

    # npx resolves the package and then FORKS, staying resident as the real server's parent for
    # nothing (~48 MB per server, measured). Hermes already supervises the child (shared death
    # supervisor), so a cached package is spawned directly; a cache miss leaves npx untouched.
    if os.path.basename(command).lower().startswith("npx"):
        # A sealed Windows payload's own npx cannot start its node through cmd.exe.
        packaged = await asyncio.to_thread(_packaged_npx_entry, command, args)
        if packaged:
            logger.debug("MCP server '%s': running %s on the packaged node", server_name, packaged[1][0])
            return packaged
        cached = _npx_cached_bin(args)
        if cached:
            direct_command, direct_args = cached
            logger.debug("MCP server '%s': using cached npx binary %s (skipping the "
                         "resident `npm exec` parent)", server_name, direct_command)
            command, args = direct_command, direct_args
    return command, args


_MCP_AVAILABLE = False
_MCP_SAMPLING_TYPES = _MCP_NOTIFICATION_TYPES = _MCP_ELICITATION_TYPES = False
sse_client: Any = None
ClientSession: Any = None
StdioServerParameters: Any = None
stdio_client: Any = None
streamable_http_client: Any = None
LATEST_PROTOCOL_VERSION = "2025-03-26"
LATEST_HANDSHAKE_VERSION = LATEST_PROTOCOL_VERSION

try:
    _MCP_AVAILABLE = importlib.util.find_spec("mcp") is not None
except Exception:
    _MCP_AVAILABLE = False

_MCP_SDK_IMPORT_ATTEMPTED = False
_MCP_SDK_IMPORT_LOCK = threading.Lock()
_MCP_SDK_PROBED_SESSION: Any = None
_MCP_SDK_IMPORT_ERROR: Optional[str] = None
_DeadlockError = getattr(getattr(importlib, "_bootstrap", None), "_DeadlockError", RuntimeError)
_SDK_HTTPX_MOD: Any = None

_MCP_TYPE_EXPORTS = (
    "CreateMessageResult", "CreateMessageResultWithTools", "ErrorData",
    "SamplingCapability", "SamplingToolsCapability", "TextContent", "ToolUseContent",
    "ElicitRequestParams", "ElicitResult",
    "ServerNotification", "ToolListChangedNotification",
    "PromptListChangedNotification", "ResourceListChangedNotification",
)
_MCP_SDK_LAZY_SYMBOLS = frozenset(_MCP_TYPE_EXPORTS)


def __getattr__(name: str):
    if name in _MCP_SDK_LAZY_SYMBOLS:
        _ensure_mcp_sdk()
        if name in globals():
            return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _sdk_unavailable_error(server_name: str) -> ImportError:
    if _MCP_SDK_IMPORT_ERROR:
        return ImportError(
            f"MCP server '{server_name}' requires the 'mcp' Python SDK, but importing it "
            f"failed ({_MCP_SDK_IMPORT_ERROR}). It is retried on the next connect; if this persists, "
            "run `hermes pm repair`."
        )
    return ImportError(
        f"MCP server '{server_name}' requires the 'mcp' Python SDK, but it is not "
        "installed. Run `hermes setup` to install MCP support, then retry."
    )


def _import_with_deadlock_retry(module_name: str):
    for attempt in range(6):
        try:
            return importlib.import_module(module_name)
        except _DeadlockError:
            if attempt == 5:
                raise
            time.sleep(0.02 * (attempt + 1))


def _ensure_mcp_sdk() -> bool:
    """Lazily import pinned mcp 2.x SDK on first use (keeps CLI startup import free)."""
    global _MCP_SDK_IMPORT_ATTEMPTED, _MCP_AVAILABLE
    global _MCP_SAMPLING_TYPES, _MCP_NOTIFICATION_TYPES, _MCP_ELICITATION_TYPES
    global ClientSession, StdioServerParameters, stdio_client, streamable_http_client, sse_client
    global LATEST_PROTOCOL_VERSION, LATEST_HANDSHAKE_VERSION, _JSONRPC_METHOD_NOT_FOUND
    global _MCP_SDK_IMPORT_ERROR, _MCP_SDK_PROBED_SESSION

    if not _MCP_AVAILABLE:
        return False
    if _MCP_SDK_IMPORT_ATTEMPTED:
        return _MCP_AVAILABLE
    with _MCP_SDK_IMPORT_LOCK:
        if _MCP_SDK_IMPORT_ATTEMPTED:
            return _MCP_AVAILABLE
        try:
            mcp_mod = _import_with_deadlock_retry("mcp")
            stdio_mod = _import_with_deadlock_retry("mcp.client.stdio")
            http_mod = _import_with_deadlock_retry("mcp.client.streamable_http")
            sse_mod = _import_with_deadlock_retry("mcp.client.sse")
            session_mod = _import_with_deadlock_retry("mcp.client.session")
            types_mod = _import_with_deadlock_retry("mcp.types")
        except ModuleNotFoundError as exc:
            _MCP_SDK_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"
            if exc.name == "mcp" or (exc.name or "").startswith("mcp."):
                _MCP_AVAILABLE = False
                _MCP_SDK_IMPORT_ATTEMPTED = True
            return False
        except Exception as exc:
            _MCP_SDK_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"
            logger.warning("MCP SDK import failed (%s) -- retrying on next connect", _MCP_SDK_IMPORT_ERROR, exc_info=True)
            return False

        if ClientSession is None or ClientSession is _MCP_SDK_PROBED_SESSION:
            ClientSession = mcp_mod.ClientSession
            _MCP_SDK_PROBED_SESSION = ClientSession
        if StdioServerParameters is None:
            StdioServerParameters = mcp_mod.StdioServerParameters
        if stdio_client is None:
            stdio_client = stdio_mod.stdio_client
        if streamable_http_client is None:
            streamable_http_client = http_mod.streamable_http_client
        if sse_client is None:
            sse_client = sse_mod.sse_client
        LATEST_PROTOCOL_VERSION = getattr(types_mod, "LATEST_PROTOCOL_VERSION", LATEST_PROTOCOL_VERSION)
        LATEST_HANDSHAKE_VERSION = getattr(session_mod, "LATEST_HANDSHAKE_VERSION", LATEST_PROTOCOL_VERSION)
        _JSONRPC_METHOD_NOT_FOUND = getattr(types_mod, "METHOD_NOT_FOUND", _JSONRPC_METHOD_NOT_FOUND)
        for sym in _MCP_TYPE_EXPORTS:
            if hasattr(types_mod, sym):
                globals()[sym] = getattr(types_mod, sym)
        _MCP_SAMPLING_TYPES = _MCP_ELICITATION_TYPES = _MCP_NOTIFICATION_TYPES = True
        _MCP_SDK_IMPORT_ERROR = None
        _MCP_SDK_IMPORT_ATTEMPTED = True
        return True


def sdk_httpx():
    """Return the httpx module used by mcp 2.x (httpx2), falling back to httpx if absent."""
    global _SDK_HTTPX_MOD
    if _SDK_HTTPX_MOD is not None:
        return _SDK_HTTPX_MOD
    for name in ("httpx2", "httpx"):
        try:
            _SDK_HTTPX_MOD = importlib.import_module(name)
            return _SDK_HTTPX_MOD
        except ImportError:
            continue
    return None


async def _paginate_full_list(list_method, items_attr: str, server_name: str,
                              cache_meta_out: Optional[dict] = None):
    """Drain a paginated ``list_*`` call by following ``nextCursor``; ``cache_meta_out`` gets the
    first page's SEP-2549 hints. Callers must hold the server's ``_rpc_lock``."""
    items: list = []
    cursor = None
    for _ in range(_MCP_LIST_MAX_PAGES):
        if not cursor:
            result = await list_method()
        else:
            from mcp.types import PaginatedRequestParams  # health: allow PLC0415 -- keep mcp SDK lazy on startup
            result = await list_method(params=PaginatedRequestParams(cursor=cursor))
        if cache_meta_out is not None and not items:
            for key, snake, camel in (("ttl_ms", "ttl_ms", "ttlMs"), ("cache_scope", "cache_scope", "cacheScope")):
                hint = mcp_field(result, snake, camel)
                if hint is not None:
                    cache_meta_out[key] = hint
        items.extend(getattr(result, items_attr, None) or [])
        cursor = mcp_field(result, "next_cursor", "nextCursor")
        if not isinstance(cursor, str) or not cursor:
            break
    else:
        logger.warning("MCP server '%s': %s pagination exceeded %d pages; truncating at %d items",
                       server_name, items_attr, _MCP_LIST_MAX_PAGES, len(items))
    return items


