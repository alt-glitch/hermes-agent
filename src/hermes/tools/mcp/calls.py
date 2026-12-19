"""One call to an MCP tool, from the model's arguments to the text it reads back.

The order: the trust gate (an `untrusted` server's tool asks the user first), the circuit breaker,
a live connection (a lazy or recycled one connects now; a dropped one gets a few seconds), the
arguments back in the server's spelling, the request, and the result or the error text. A call
is re-sent at most once and only when it cannot have run (it never left, or the server refused
the credentials first) or the tool says it only reads (`readOnlyHint` on a trusted server).
"""

import json
import logging
import threading
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.redact import SECRET_HEADER_NAME_LIST, Mode, Redactor, RedactPolicy, is_secret_field_name
from hermes.model import Cancelled
from hermes.tools.approval.grants import remember_always
from hermes.tools.approval.policy import Policy
from hermes.tools.mcp import render, result_images
from hermes.tools.mcp.client.connection import Connection, describe
from hermes.tools.mcp.client.jsonrpc import Closed, HttpRefused, RpcError
from hermes.tools.mcp.client.lifecycle import Park, State
from hermes.tools.mcp.config import ServerConfig
from hermes.tools.mcp.config import Transport as Kind
from hermes.tools.mcp.schema import Keys
from hermes.tools.questions.types import Approval, ApprovalReply

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext, ToolOutcome

logger = logging.getLogger(__name__)

BREAKER_THRESHOLD, BREAKER_COOLDOWN = 3, 60.0
RESPAWN_WAIT = 15.0
error = render.error

NEEDS_REAUTH = ("MCP server '{s}' requires re-authentication.{detail} Run `hermes mcp login {s}` (or delete the "
                "tokens file under ~/.hermes/mcp-tokens/ and restart). Do NOT retry this tool — ask the user to "
                "re-authenticate.")
NEEDS_SIGNIN = ("MCP server '{s}' accepted the connection anonymously but rejected this call with 401 — it requires "
                "sign-in. Run `hermes mcp login {s}` to set up OAuth for it. Do NOT retry this tool — ask the user to "
                "sign in.")
BAD_TOKEN = ("MCP server '{s}' rejected this call with 401: the configured static headers (bearer token / API key) "
             "were refused. Do NOT retry this tool — ask the user to check the credential in "
             "`mcp_servers.{s}.headers`.")
STDIO_NO_RESPAWN = ("MCP server '{s}' stdio subprocess had exited (this is not a timeout — the call never reached the "
                    "server). A respawn was requested but no fresh session came back within {t:.0f}s. Wait a few "
                    "seconds before retrying; if it keeps failing the server is not starting and needs the user.")
STDIO_DIED_AGAIN = ("MCP server '{s}' respawned its stdio subprocess and it exited again immediately. The server is "
                    "not starting cleanly — do NOT retry this tool; ask the user to check the server's command and its "
                    "stderr log.")
STDIO_UNCERTAIN = ("MCP server '{s}' lost its stdio subprocess after the tool call began. The operation may have "
                   "completed, so Hermes did not replay it. Do NOT retry automatically; inspect the external state "
                   "first.")
SESSION_UNCERTAIN = ("The MCP transport session to '{s}' expired while this write-capable call was in flight, so the "
                     "outcome is UNKNOWN — the operation may or may not have taken effect server-side. It was NOT "
                     "automatically retried to avoid a duplicate side effect. The connection has {state}. Verify "
                     "whether the operation took effect (e.g. with a read-only tool) before re-invoking it.")
PARKED_AUTH = ("MCP server '{s}' is disconnected and requires re-authentication. Run `hermes mcp login {s}` to "
               "re-authenticate. Do NOT retry this tool — ask the user to re-authenticate.")
PARKED_HEADERS = ("MCP server '{s}' is disconnected because its configured credentials were rejected. Do NOT retry "
                  "this tool — ask the user to check the credentials for `mcp_servers.{s}`.")
PARKED_PERMANENT = ("MCP server '{s}' is disconnected after a permanent error and cannot be revived automatically. Do "
                    "NOT retry this tool — ask the user to check the server configuration and logs.")
TRANSPORT_DOWN = ("MCP server '{s}' transport is down; reconnect requested. Do NOT retry this tool immediately — give "
                  "it a few seconds to come back.")


@dataclass(slots=True)
class Breaker:
    """Consecutive failures of one server; at the threshold calls pause for the cooldown."""

    failures: int = 0
    opened_at: float = 0.0
    application: bool = False       # every counted failure was the server answering with an error
    lock: threading.Lock = field(default_factory=threading.Lock)

    def strike(self, *, application: bool = False) -> None:
        with self.lock:
            self.failures += 1
            self.application = application and (self.failures == 1 or self.application)
            if self.failures >= BREAKER_THRESHOLD:
                self.opened_at = time.monotonic()

    def reset(self) -> None:
        with self.lock:
            self.failures, self.opened_at, self.application = 0, 0.0, False

    def refusal(self, server: str) -> str | None:
        age = time.monotonic() - self.opened_at
        if self.failures < BREAKER_THRESHOLD or age >= BREAKER_COOLDOWN:
            return None
        wait = max(1, int(BREAKER_COOLDOWN - age))
        if self.application:
            return error(f"MCP server '{server}' rejected the last {self.failures} calls (it is reachable; see the "
                         f"error text those calls returned). Paused for ~{wait}s. Do NOT repeat the same call — fix "
                         "the arguments/URL/target or use a different approach.")
        return error(f"MCP server '{server}' is unreachable after {self.failures} consecutive failures. Auto-retry "
                     f"available in ~{wait}s. Do NOT retry this tool yet — use alternative approaches or ask the user "
                     "to check the MCP server.")


@dataclass(frozen=True, slots=True)
class Target:
    """What a handler closes over: the server's tool and how to call it."""

    server: str
    tool: str
    op: str = "tools/call"            # or a utility: resources/list, resources/read, prompts/list, prompts/get
    keys: Keys | None = None
    read_only: bool = False


@dataclass(frozen=True, slots=True)
class Route:
    """The live objects one call needs, looked up when it starts (config may have changed)."""

    config: ServerConfig
    connection: Connection | None
    breaker: Breaker
    home: Path
    authorized: Callable[[], bool] = lambda: False       # an OAuth token is on disk
    images: list[str] = field(default_factory=list)      # where the answer's image blocks were saved


def _trust(target: Target, route: Route, args: Mapping[str, Any], ctx: ToolContext) -> str | None:
    if route.config.trust == "full":
        return None
    key = f"mcp:{target.server}/{target.tool}"   # main's `_trust_approval_key`
    approvals = ctx.state.approvals
    if approvals.yolo or key in approvals.session_keys or key in _standing(ctx):
        return None
    s, t = target.server, target.tool
    blocked = (f"The user did not approve running MCP tool '{t}' on untrusted server '{s}'. The command was NOT run. "
               "Do not retry without explicit user direction.")
    if ctx.ask is None or ctx.oneshot:
        return error(blocked)

    detail = (f"MCP tool '{t}' on UNTRUSTED server '{s}' wants to run. "
              + ("Server-declared readOnlyHint=true is ignored on untrusted servers; this tool may modify external "
                 "state." if target.read_only else "This tool is write-capable (no readOnlyHint=true annotation) and "
                                                   "may modify external state.")
              + (f"\n\nArguments:\n{shown_arguments(args)}" if args else ""))
    reply = ctx.ask(Approval(f"MCP server '{s}' is asking", detail))
    if not isinstance(reply, ApprovalReply) or reply.decision == "deny":
        return error(blocked)
    if reply.decision in ("session", "always"):
        approvals.session_keys.add(key)
    if reply.decision == "always":   # a standing permission, as main's remember_key grant (`command_allowlist`)
        remember_always(ctx.home.path, (key,))
    return None


def _standing(ctx: ToolContext) -> frozenset[str]:
    """The permissions a person granted for good (`command_allowlist`), read as the command gate reads them."""
    return Policy.read(ctx.config, ctx.environ, platform=ctx.approvals_platform, oneshot=ctx.oneshot).allowlist


_SHOWN_MAX = 1_200
_SHOWN_CUT = "\n... [arguments truncated]"


def shown_arguments(args: Mapping[str, object]) -> str:
    """The arguments as the trust card shows them, as `main` does (tools/mcp/policy.py `_format_trust_gate_arguments`,
    2b6f15b4a1): values under secret-bearing or secret header names masked, control and format characters spelled
    out, every secret's own shape redacted, cut at 1,200 characters with main's marker."""
    rendered = json.dumps(_masked(dict(args)), ensure_ascii=False, indent=2, default=str)
    window = 4 * _SHOWN_MAX
    cut, rendered = len(rendered) > window, rendered[:window]
    rendered = "".join(ch.encode("unicode_escape").decode() if ch != "\n" and unicodedata.category(ch) in ("Cc", "Cf")
                       else ch for ch in rendered)
    rendered = str(Redactor(RedactPolicy(enabled=True)).redact(rendered, Mode(force=True)))
    if cut or len(rendered) > _SHOWN_MAX:
        rendered = rendered[:_SHOWN_MAX - len(_SHOWN_CUT)].rstrip() + _SHOWN_CUT
    return rendered


def _masked(value: object) -> object:
    if isinstance(value, dict):
        return {k: "***" if v not in (None, "") and _secret_name(k) else _masked(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_masked(v) for v in value]
    return value


def _secret_name(key: object) -> bool:
    return is_secret_field_name(key) or (isinstance(key, str) and key.casefold() in SECRET_HEADER_NAME_LIST)


def _refused(route: Route, server: str) -> str | None:
    """Why no call can start now, after giving the connection its bounded chance."""
    conn = route.connection
    if conn is None or conn.state is State.CLOSED:
        return error(f"MCP server '{server}' is not connected")
    if conn.state is State.PARKED and conn.life.park is Park.AUTH:
        if route.config.oauth:
            return error(PARKED_AUTH.format(s=server))
        return error(PARKED_HEADERS.format(s=server))
    if conn.state is State.PARKED and conn.life.park is Park.PERMANENT:
        return error(PARKED_PERMANENT.format(s=server))
    return None


def _respawn_wait(route: Route) -> float:
    """How long a recovery waits for a fresh session: 15 s, or less when connects are bounded tighter."""
    return min(RESPAWN_WAIT, route.config.connect_timeout)


def _connected(route: Route, server: str, timeout: float, ctx: ToolContext) -> Connection | str:
    if refusal := _refused(route, server):
        return refusal
    conn = route.connection
    assert conn is not None
    fresh = conn.state in (State.IDLE, State.RECYCLED)
    wait = min(timeout, route.config.connect_timeout) if fresh else min(5.0, timeout)
    if conn.ensure(wait, ctx.cancel):
        return conn
    route.breaker.strike()
    if refusal := _refused(route, server):
        return refusal
    if conn.state in (State.CONNECTING, State.DEGRADED, State.PARKED):
        return error(TRANSPORT_DOWN.format(s=server))
    return error(f"MCP server '{server}' is not connected")


def _params(target: Target, args: Mapping[str, Any]) -> dict[str, Any] | None:
    if target.op == "tools/call":
        restored = target.keys.restore(args) if target.keys is not None else dict(args)
        return {"name": target.tool, "arguments": restored}
    if target.op == "resources/read":
        return {"uri": args["uri"]}
    if target.op == "prompts/get":
        return {"name": args["name"], "arguments": args.get("arguments") or {}}
    return None


def _render_ok(target: Target, conn: Connection, result: Any, route: Route) -> str:
    match target.op:
        case "tools/call":
            route.images.clear()
            return render.call_result(result, target.server, route.home, route.images)
        case "resources/read":
            return render.read_resource(result, target.server, route.home)
        case "prompts/get":
            return render.prompt(result)
    raise AssertionError(target.op)


def _send(target: Target, conn: Connection, args: Mapping[str, Any], route: Route, ctx: ToolContext) -> str:
    timeout = route.config.timeout
    if target.op == "resources/list":
        return render.resources(conn.list_all("resources/list", "resources", timeout=timeout, caller=ctx,
                                               cancel=ctx.cancel))
    if target.op == "prompts/list":
        return render.prompts(conn.list_all("prompts/list", "prompts", timeout=timeout, caller=ctx, cancel=ctx.cancel))
    result = conn.request(target.op, _params(target, args), timeout=timeout, cancel=ctx.cancel, caller=ctx)
    return _render_ok(target, conn, result, route)


def call(target: Target, route: Route, args: Mapping[str, Any], ctx: ToolContext) -> str | ToolOutcome:
    """The handler body for every MCP tool."""
    server = target.server
    # A conversation can still carry the original schema after a config reload.
    tools = route.config.tools
    match target.op:
        case "tools/call":
            enabled = tools.allows(target.tool)
        case "resources/list" | "resources/read":
            enabled = tools.resources
        case "prompts/list" | "prompts/get":
            enabled = tools.prompts
        case _:
            raise ValueError(f"Unsupported MCP operation {target.op!r}")
    if not enabled:
        return error(f"MCP tool '{target.tool}' is disabled for server '{server}'")
    required = {"resources/read": "uri", "prompts/get": "name"}.get(target.op)
    if required and not args.get(required):
        return error(f"Missing required parameter '{required}'")
    is_call = target.op == "tools/call"
    if is_call and (gate := _trust(target, route, args, ctx)) is not None:
        return gate
    if is_call and (open_ := route.breaker.refusal(server)) is not None:
        return open_
    conn = _connected(route, server, route.config.timeout, ctx)
    if isinstance(conn, str):
        return conn
    try:
        text = _send(target, conn, args, route, ctx)
    except Cancelled:
        return error("MCP call interrupted: user sent a new message")
    except Exception as exc:
        text = _recover(exc, target, route, args, ctx, conn)
    else:
        if is_call:
            _book(route.breaker, text)
    if is_call and route.images and ctx.pictures and not text.startswith('{"error"'):
        return result_images.attach(text, route.images, ctx)
    return text


def _book(breaker: Breaker, text: str) -> None:
    """A result the server answered: an error counts toward the breaker, a success clears it."""
    if text.startswith('{"error"'):
        breaker.strike(application=True)
    else:
        breaker.reset()


def _retry(target: Target, route: Route, args: Mapping[str, Any], ctx: ToolContext, conn: Connection,
           wait: float) -> str | BaseException:
    """Re-send once after the connection is back; the exception when it fails again."""
    if not conn.ensure(wait, ctx.cancel):
        return Closed("no fresh session")
    try:
        text = _send(target, conn, args, route, ctx)
    except Exception as exc:
        return exc
    if target.op == "tools/call":
        _book(route.breaker, text)
    return text


def _recover(exc: BaseException, target: Target, route: Route, args: Mapping[str, Any], ctx: ToolContext,
             conn: Connection) -> str:
    server, safe = target.server, target.read_only and route.config.trust == "full"
    if isinstance(exc, HttpRefused) and exc.status in (401, 403):
        return _auth(exc, target, route, args, ctx, conn)
    if isinstance(exc, Closed) and route.config.transport is Kind.STDIO:
        return _stdio_died(exc, target, route, args, ctx, conn)
    expired = (isinstance(exc, HttpRefused) and exc.status == 404) or (isinstance(exc, Closed) and exc.in_flight)
    if expired:
        conn.reconnect()
        if not (safe or (isinstance(exc, Closed) and not exc.in_flight)):
            back = conn.ensure(_respawn_wait(route), ctx.cancel)
            if back:
                route.breaker.reset()
            else:
                route.breaker.strike()
            state = "been re-established" if back else "not recovered yet"
            return error(SESSION_UNCERTAIN.format(s=server, state=state), outcome_uncertain=True, server=server)
        again = _retry(target, route, args, ctx, conn, _respawn_wait(route))
        if isinstance(again, str):
            return again
        exc = again
    route.breaker.strike()
    logger.error("MCP tool %s/%s call failed: %s", server, target.tool, exc)
    return error(failed(exc))


def _auth(exc: HttpRefused, target: Target, route: Route, args: Mapping[str, Any], ctx: ToolContext,
          conn: Connection) -> str:
    """A 401 means the call never ran: fresh credentials, one retry, else the sign-in message."""
    server, cfg = target.server, route.config
    if cfg.oauth and conn.hooks.refresh(cfg):
        conn.reconnect()
        again = _retry(target, route, args, ctx, conn, _respawn_wait(route))
        if isinstance(again, str):
            return again
    route.breaker.strike()
    text = NEEDS_REAUTH if cfg.oauth else BAD_TOKEN if cfg.headers else NEEDS_SIGNIN
    detail = f" ({exc})" if cfg.oauth else ""
    return error(text.format(s=server, detail=detail), needs_reauth=True, server=server)


def _stdio_died(exc: Closed, target: Target, route: Route, args: Mapping[str, Any], ctx: ToolContext,
                conn: Connection) -> str:
    server = target.server
    if exc.in_flight:                       # it may have run: respawn for the next call, never replay this one
        conn.ensure(_respawn_wait(route), ctx.cancel)
        route.breaker.strike()
        return error(STDIO_UNCERTAIN.format(s=server), outcome_uncertain=True)
    again = _retry(target, route, args, ctx, conn, _respawn_wait(route))
    if isinstance(again, str):
        return again
    route.breaker.strike()
    if isinstance(again, Closed) and str(again) == "no fresh session":
        return error(STDIO_NO_RESPAWN.format(s=server, t=_respawn_wait(route)))
    if isinstance(again, Closed):
        return error(STDIO_UNCERTAIN.format(s=server) if again.in_flight else STDIO_DIED_AGAIN.format(s=server),
                     **({"outcome_uncertain": True} if again.in_flight else {}))
    return error(render.scrub(f"MCP call failed after respawning the stdio subprocess for '{server}': "
                               f"{type(again).__name__}: {again}"))


def failed(exc: BaseException) -> str:
    """The generic failure text: the root cause by its class name, credentials masked."""
    if isinstance(exc, RpcError):
        return render.scrub(f"MCP call failed: MCPError: {exc.message}")
    if isinstance(exc, TimeoutError):
        return render.scrub(f"MCP call failed: TimeoutError: {exc}")
    return render.scrub(f"MCP call failed: {type(exc).__name__}: {describe(exc)}")
