"""TS15: the MCP connection lifecycle, end to end above the transport.

The real manager (discovery, connect claims, wakes), ``MCPServerTask`` with its ``Lifecycle`` table,
and the tool-call recovery path run against a fake HTTP transport on the MCP loop. The loop's clock
is virtual and moves only when a rule moves it, so hours of backoff and parked self-probes take
milliseconds. Invariants:

- liveness: a server usable again (reachable, configured right, credentials good) is LIVE within
  ``PROBE_INTERVAL_MAX`` plus one backoff of clock time, with no help from a person;
- no retry storm: after a permanent failure the next attempt waits ``PROBE_INTERVAL`` unless
  something asked for it (one grace retry for an auth failure on a healthy session); after rejected
  header credentials there is no attempt at all until the credentials change or a person asks;
- at most once: a write-capable call the server ran is never run again by a recovery;
- one attempt per (profile, server) at a time, under concurrent discovery and shutdown mid-connect,
  and a server shut down mid-connect never appears afterwards.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections import Counter
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule, run_state_machine_as_test
from mcp import types as mcp_types
from mcp.shared.exceptions import MCPError

from hermes_constants import get_hermes_home
from tools.mcp import connection, handlers, manager, runtime, transport
from tools.mcp.auth import OAuthNonInteractiveError
from tools.mcp.errors import McpCredentialsRejectedError, NonMcpEndpointError
from tools.mcp.lifecycle import BACKOFF_MAX, JITTER, PROBE_INTERVAL, PROBE_INTERVAL_MAX, State
from tools.mcp.models import get_runtime_store
from tools.registry import registry

STORE = get_runtime_store()
LIVENESS_BOUND = PROBE_INTERVAL_MAX + BACKOFF_MAX * (1 + JITTER) + 1
SERVER = "svc"
RACER = "racer"


class VirtualClockLoop(asyncio.SelectorEventLoop):
    """An event loop whose clock moves only when the test moves it. Its selector never sleeps on a
    timer (only the test can make one due), so it blocks until another thread schedules work."""

    def __init__(self) -> None:
        super().__init__()
        self.now = 0.0
        selector = self._selector  # ty: ignore[missing-attribute]
        real_select = selector.select
        selector.select = lambda timeout=None: real_select(None if timeout is None or timeout > 0 else 0)

    def time(self) -> float:
        return self.now


async def _settle(loop: VirtualClockLoop) -> None:
    """Run until nothing is ready and no timer is due."""
    for _ in range(100_000):
        await asyncio.sleep(0)
        due = any(h.when() <= loop.now for h in loop._scheduled if not h.cancelled())  # ty: ignore[missing-attribute]
        if not loop._ready and not due:  # ty: ignore[missing-attribute]
            return
    raise AssertionError("MCP loop never settled")


async def _advance(loop: VirtualClockLoop, target: float) -> None:
    """Move the clock to *target*, stopping at every timer on the way so each fires at its time."""
    while True:
        await _settle(loop)
        timers = [h.when() for h in loop._scheduled if not h.cancelled()]  # ty: ignore[missing-attribute]
        nxt = min(timers, default=None)
        if nxt is None or nxt > target:
            loop.now = max(loop.now, target)
            await _settle(loop)
            return
        loop.now = max(loop.now, nxt)


def _tool(name: str, read_only: bool) -> mcp_types.Tool:
    return mcp_types.Tool.model_validate({
        "name": name,
        "description": f"{name} for the lifecycle test",
        "inputSchema": {"type": "object", "properties": {"nonce": {"type": "string"}}, "required": ["nonce"]},
        "annotations": {"readOnlyHint": read_only},
    })


class FakeServer:
    """The remote server and its network as the rules set them; records what the client did."""

    def __init__(self, kind: str) -> None:
        self.kind = kind                  # plain | header | oauth
        self.reachable = True
        self.broken = False               # answers a non-MCP page: a permanent failure
        self.token = "tok-0"              # the header credential the server accepts
        self.oauth_ok = True
        self.epoch = 0                    # a restart forgets older sessions (TS SDK answers 400)
        self.sessions: list[FakeSession] = []
        self.open: Counter = Counter()    # connect attempts in progress per server name
        self.max_open: Counter = Counter()
        self.attempts: list[tuple[float, str, str]] = []   # (clock, server, outcome)
        self.writes: Counter = Counter()  # nonce -> times write_item ran
        self.reads: Counter = Counter()
        self.call_fault: str | None = None
        self.gate: asyncio.Event | None = None
        self.gated: threading.Event = threading.Event()

    def connect_error(self, name: str, config: dict) -> Exception | None:
        if name == RACER:   # a second, healthy server for the connect races
            return None
        if not self.reachable:
            return ConnectionRefusedError("connection refused")
        if self.broken:
            return NonMcpEndpointError("served text/html, not MCP")
        if self.kind == "header" and config.get("headers", {}).get("Authorization") != f"Bearer {self.token}":
            return McpCredentialsRejectedError("credentials rejected (HTTP 401)", status=401)
        if self.kind == "oauth" and not self.oauth_ok:
            return OAuthNonInteractiveError("no usable token")
        return None

    async def run(self, task, config: dict) -> str:
        """A transport runner (``connection.TRANSPORTS`` entry): resolve inputs like the HTTP one,
        then open a session or fail the way the server would."""
        name = task.name
        self.open[name] += 1
        self.max_open[name] = max(self.max_open[name], self.open[name])
        try:
            if self.gate is not None and name == RACER and not self.gated.is_set():
                self.gated.set()        # only the first racer attempt waits: a second one shows at once
                await self.gate.wait()
            inputs, header_names = transport._connect_inputs(name, config)
            task._resolved_identity = handlers._identity_digest(inputs)
            task._sends_header_credentials = bool(header_names)
            error = self.connect_error(name, config)
            now = asyncio.get_running_loop().time()
            self.attempts.append((now, name, type(error).__name__ if error else "ok"))
            if error is not None:
                raise error
            session = FakeSession(self, name)
            if name == SERVER:
                self.sessions.append(session)
            return await task._serve_transport(self._open(session), "FAKE", 30.0)
        finally:
            self.open[name] -= 1

    @asynccontextmanager
    async def _open(self, session: FakeSession):
        async with asyncio.TaskGroup() as group:
            watcher = group.create_task(session.watch())
            try:
                yield session
            finally:
                watcher.cancel()

    def die(self, abrupt: bool) -> None:
        self.reachable = False
        for session in self.sessions:
            session.dead = True
            if abrupt:
                session.dropped.set()

    def usable(self, config_token: str) -> bool:
        if not self.reachable or self.broken:
            return False
        if self.kind == "header":
            return config_token == self.token
        return self.kind != "oauth" or self.oauth_ok


class FakeSession:
    def __init__(self, server: FakeServer, name: str) -> None:
        self.server = server
        self.name = name
        self.epoch = server.epoch
        self.dead = False
        self.dropped = asyncio.Event()

    async def watch(self) -> None:
        await self.dropped.wait()
        raise ConnectionResetError("stream dropped")

    def _check(self) -> None:
        if self.name == RACER:
            return
        if self.dead:
            raise ConnectionError("Connection closed")
        if self.epoch != self.server.epoch:
            raise MCPError(-32000, "Bad Request: No valid session ID provided")
        if self.server.kind == "oauth" and not self.server.oauth_ok:
            raise OAuthNonInteractiveError("token revoked")

    async def initialize(self):
        self._check()
        return SimpleNamespace(capabilities=SimpleNamespace(tools=object(), resources=None, prompts=None))

    async def send_ping(self) -> None:
        self._check()

    async def list_tools(self, params=None):
        self._check()
        return SimpleNamespace(tools=[_tool("read_item", True), _tool("write_item", False)], next_cursor=None)

    async def call_tool(self, name: str, arguments: dict, **_kwargs):
        self._check()
        fault, self.server.call_fault = self.server.call_fault, None
        if fault == "die_before":
            self._die_and_restart()
            raise ConnectionError("Connection closed")
        (self.server.writes if name == "write_item" else self.server.reads)[arguments["nonce"]] += 1
        if fault == "die_after":
            self._die_and_restart()
            raise ConnectionError("Connection closed")
        return mcp_types.CallToolResult.model_validate({"content": [{"type": "text", "text": json.dumps(arguments)}]})

    def _die_and_restart(self) -> None:
        """The connection broke and the server came back as a new process: old sessions are gone."""
        self.dead = True
        self.server.epoch += 1


def _config(kind: str, token: str) -> dict:
    cfg: dict = {"url": "http://fake.invalid/mcp", "skip_preflight": True, "trust": "full"}
    if kind == "header":
        cfg["headers"] = {"Authorization": f"Bearer {token}"}
    if kind == "oauth":
        cfg["auth"] = "oauth"
    return cfg


def _write_config(servers: dict[str, dict]) -> None:
    (get_hermes_home() / "config.yaml").write_text(json.dumps({"mcp_servers": servers}), encoding="utf-8")  # JSON is YAML


class Lifecycle(RuleBasedStateMachine):
    """One server ``svc`` (plain, header-credential or OAuth) through outages, restarts, bad
    config and credentials, discovery passes, reloads and calls; ``racer`` for connect races."""

    @initialize(kind=st.sampled_from(["plain", "header", "oauth"]))
    def boot(self, kind: str) -> None:
        self.fake = FakeServer(kind)
        self.kind = kind
        self.config_token = "tok-0"
        self.loop = VirtualClockLoop()
        thread = threading.Thread(target=self.loop.run_forever, name="mcp-event-loop", daemon=True)
        with STORE.lock:
            STORE.loop, STORE.thread = self.loop, thread
            STORE.connect_retry_after.clear()
            STORE.connect_failures.clear()
        thread.start()
        connection.TRANSPORTS["http"] = self.fake.run
        tokens = get_hermes_home() / "mcp-tokens"
        tokens.mkdir(parents=True, exist_ok=True)
        (tokens / f"{SERVER}.json").write_text('{"access_token": "a0", "token_type": "Bearer"}', encoding="utf-8")
        self.oauth_writes = 0
        self.usable_since: float | None = 0.0
        self.nonce = 0
        self.asked = 0                      # rules that may legitimately start an attempt
        self.attempts_seen = 0
        self.last_permanent: tuple[float, int, str] | None = None   # (clock, asked, outcome)
        self.grace_spent = False             # the one quick retry an OAuth failure may get
        self.credentials_rejected: tuple[str, int] | None = None   # (config token, asked)
        _write_config({SERVER: _config(kind, self.config_token)})
        manager.register_mcp_servers({SERVER: _config(kind, self.config_token)})
        self.settle()
        assert self.task.lifecycle.state is State.LIVE

    def teardown(self) -> None:
        runtime.shutdown_mcp_servers()

    @property
    def task(self):
        return STORE.servers[SERVER]

    def on_loop(self, coro_factory, timeout: float = 60.0):
        return runtime._run_on_mcp_loop(coro_factory, timeout=timeout)

    def settle(self) -> None:
        self.on_loop(lambda: _advance(self.loop, self.loop.now))
        self.check_attempts()

    def note_usable(self, session_lost: bool = False) -> None:
        """Track since when the server has been usable; an event that cut the live session restarts
        the clock (the client cannot know before its next request or keepalive)."""
        usable = self.fake.usable(self.config_token)
        if not usable:
            self.usable_since = None
        elif self.usable_since is None or session_lost:
            self.usable_since = self.loop.now

    def check_attempts(self) -> None:
        """No retry storm: read every attempt since the last check, in order."""
        for when, name, outcome in self.fake.attempts[self.attempts_seen:]:
            if name != SERVER:
                continue
            if self.last_permanent is not None:
                at, asked, kind = self.last_permanent
                if asked == self.asked and when - at < PROBE_INTERVAL:
                    assert kind == "OAuthNonInteractiveError" and not self.grace_spent, (
                        f"{kind} at {at} retried at {when} with nothing asking for it")
                    self.grace_spent = True
            if self.credentials_rejected is not None:
                token, asked = self.credentials_rejected
                assert token != self.config_token or asked != self.asked, (
                    "rejected header credentials retried before they changed or a person asked")
            permanent = outcome in ("NonMcpEndpointError", "McpCredentialsRejectedError", "OAuthNonInteractiveError")
            # Only the attempt right after a permanent failure is bound; a transient one backs off.
            self.last_permanent = (when, self.asked, outcome) if permanent else None
            if outcome == "ok":
                self.grace_spent = False
            self.credentials_rejected = (
                (self.config_token, self.asked) if outcome == "McpCredentialsRejectedError" else None)
        self.attempts_seen = len(self.fake.attempts)

    # -- the server and its network ------------------------------------------------------------

    @rule(abrupt=st.booleans())
    def server_dies(self, abrupt: bool) -> None:
        self.fake.die(abrupt)
        self.note_usable(session_lost=True)
        self.settle()

    @rule()
    def server_returns(self) -> None:
        self.fake.reachable = True
        self.fake.epoch += 1
        self.note_usable(session_lost=True)
        self.settle()

    @rule()
    def server_restarts(self) -> None:
        self.fake.epoch += 1
        self.note_usable(session_lost=True)
        self.settle()

    @rule(broken=st.booleans())
    def misconfigured_endpoint(self, broken: bool) -> None:
        self.fake.broken = broken
        for session in self.fake.sessions:
            session.dead = session.dead or broken
        self.note_usable(session_lost=True)
        self.settle()

    @precondition(lambda self: self.kind == "header")
    @rule()
    def server_rotates_token(self) -> None:
        self.fake.token = f"tok-{len(self.fake.attempts) + 1}"
        for session in self.fake.sessions:
            session.dead = True
        self.note_usable(session_lost=True)
        self.settle()

    @precondition(lambda self: self.kind == "header")
    @rule(right=st.booleans())
    def edit_config_token(self, right: bool) -> None:
        self.config_token = self.fake.token if right else f"wrong-{self.loop.now}"
        _write_config({SERVER: _config(self.kind, self.config_token)})
        self.note_usable()
        self.settle()

    @precondition(lambda self: self.kind == "oauth")
    @rule()
    def oauth_revoked(self) -> None:
        self.fake.oauth_ok = False
        self.note_usable(session_lost=True)
        self.settle()

    @precondition(lambda self: self.kind == "oauth")
    @rule()
    def oauth_completed(self) -> None:
        """``hermes mcp login`` wrote new tokens; the next discovery pass sees the files changed."""
        self.oauth_writes += 1
        path = get_hermes_home() / "mcp-tokens" / f"{SERVER}.json"
        path.write_text(json.dumps({"access_token": f"a{self.oauth_writes}", "token_type": "Bearer"}),
                        encoding="utf-8")
        self.fake.oauth_ok = True
        self.note_usable()
        self.asked += 1
        self.discovery_pass()

    # -- the client side -----------------------------------------------------------------------

    @rule()
    def discovery_pass(self) -> None:
        self.asked += 1
        manager.register_mcp_servers({SERVER: _config(self.kind, self.config_token)})
        self.settle()

    @rule()
    def reload(self) -> None:
        self.asked += 1
        runtime.reconnect_mcp_server(SERVER)
        self.settle()

    @rule(seconds=st.sampled_from([0.5, 1, 5, 30, 61, 181, 300, 700]))
    def clock_advances(self, seconds: float) -> None:
        self.on_loop(lambda: _advance(self.loop, self.loop.now + seconds))
        self.check_attempts()

    @rule(seconds=st.sampled_from([1800, 3600, 4000, 7200]))
    def clock_jumps(self, seconds: float) -> None:
        self.clock_advances(seconds)

    def expect_live(self) -> None:
        assert self.task.lifecycle.state is State.LIVE, self.task.lifecycle

    @precondition(lambda self: self.task.session is not None and self.fake.usable(self.config_token))
    @rule(write=st.booleans(), fault=st.sampled_from([None, "die_before", "die_after", "stale"]))
    def call(self, write: bool, fault: str | None) -> None:
        """A model tool call; the connection may break before or after the server ran it, or the
        server may have restarted and forgotten the session (the 400 session gate)."""
        self.asked += 1
        self.nonce += 1
        nonce = f"n{self.nonce}"
        if fault == "stale":
            self.fake.epoch += 1
        else:
            self.fake.call_fault = fault
        tool = f"mcp__{SERVER}__{'write_item' if write else 'read_item'}"
        registry.dispatch(tool, {"nonce": nonce})
        self.fake.call_fault = None
        self.note_usable(session_lost=fault is not None)
        self.settle()
        if write:
            assert self.fake.writes[nonce] <= 1, f"write call {nonce} ran {self.fake.writes[nonce]} times"

    @precondition(lambda self: RACER not in STORE.servers and RACER not in STORE.connecting)
    @rule(shutdown_mid_connect=st.booleans())
    def concurrent_discovery(self, shutdown_mid_connect: bool) -> None:
        """Two discovery passes race for a server not connected yet; optionally a shutdown lands
        while the first attempt is still connecting."""
        cfg = _config("plain", "")
        self.fake.gate = gate = asyncio.Event()
        self.fake.gated.clear()
        first = threading.Thread(target=manager.register_mcp_servers, args=({RACER: cfg},))
        first.start()
        assert self.fake.gated.wait(10), "the first attempt never started"
        manager.register_mcp_servers({RACER: cfg})
        stopper = None
        if shutdown_mid_connect:
            stopper = threading.Thread(target=runtime.shutdown_mcp_servers, kwargs={"names": {RACER}})
            stopper.start()
            assert _wait(lambda: STORE.connecting.get(RACER) is None or STORE.connecting[RACER].revoked)
        self.loop.call_soon_threadsafe(gate.set)
        first.join(30)
        if stopper is not None:
            stopper.join(30)
        self.fake.gate = None
        self.settle()
        assert self.fake.max_open[RACER] <= 1
        if shutdown_mid_connect:
            assert RACER not in STORE.servers, "a server shut down mid-connect was published"
        else:
            assert STORE.servers[RACER].lifecycle.state is State.LIVE
        runtime.shutdown_mcp_servers(names={RACER})
        with STORE.lock:
            STORE.connect_retry_after.clear()
            STORE.connect_failures.clear()

    # -- invariants ----------------------------------------------------------------------------

    @invariant()
    def one_attempt_per_server(self) -> None:
        assert all(n <= 1 for n in self.fake.max_open.values()), dict(self.fake.max_open)

    @invariant()
    def reachable_server_reconnects(self) -> None:
        self.note_usable()
        if self.usable_since is not None and self.loop.now - self.usable_since >= LIVENESS_BOUND:
            task = self.task
            session = task.session
            healthy = session is not None and not session.dead and session.epoch == self.fake.epoch
            assert task.lifecycle.state is State.LIVE and healthy, (
                f"usable since {self.usable_since}, still {task.lifecycle.state} (healthy session: {healthy}) "
                f"at {self.loop.now}")


def _wait(predicate, timeout: float = 10.0) -> bool:
    import time

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def mcp_world(monkeypatch):
    monkeypatch.setitem(connection.TRANSPORTS, "http", connection.TRANSPORTS["http"])
    runtime.shutdown_mcp_servers()
    yield
    runtime.shutdown_mcp_servers()
    for name in list(registry.get_tool_names_for_toolset(f"mcp-{SERVER}")):
        registry.deregister(name)


def test_connection_lifecycle(mcp_world) -> None:
    run_state_machine_as_test(
        Lifecycle,
        settings=settings(max_examples=100, stateful_step_count=30, deadline=None,
                          suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much]),
    )


# Each invariant's shortest story, run every time (the random walk above may not draw it).
SCENARIOS = {
    "a transient park revives by itself": ("plain", [
        ("server_dies", {"abrupt": True}), ("clock_advances", {"seconds": 700}),
        ("server_returns", {}), ("clock_jumps", {"seconds": 4000})]),
    "rejected credentials wait for new ones": ("header", [
        ("server_rotates_token", {}), ("clock_jumps", {"seconds": 4000}), ("clock_jumps", {"seconds": 7200}),
        ("edit_config_token", {"right": True}), ("clock_jumps", {"seconds": 4000})]),
    "an OAuth park revives on new tokens": ("oauth", [
        ("oauth_revoked", {}), ("clock_advances", {"seconds": 700}), ("oauth_completed", {}), ("expect_live", {})]),
    "a permanent failure is not retried in a storm": ("plain", [
        ("misconfigured_endpoint", {"broken": True}), ("clock_jumps", {"seconds": 7200}),
        ("misconfigured_endpoint", {"broken": False}), ("clock_jumps", {"seconds": 4000})]),
    "a write cut after the server ran it is not replayed": ("plain", [
        ("call", {"write": True, "fault": "die_after"}), ("call", {"write": True, "fault": "stale"}),
        ("call", {"write": False, "fault": "die_after"})]),
    "racing discoveries and a shutdown mid-connect": ("plain", [
        ("concurrent_discovery", {"shutdown_mid_connect": False}),
        ("concurrent_discovery", {"shutdown_mid_connect": True})]),
}


@pytest.mark.parametrize("story", SCENARIOS)
def test_lifecycle_story(mcp_world, story: str) -> None:
    kind, steps = SCENARIOS[story]
    machine = Lifecycle()
    try:
        machine.boot(kind)
        for step, kwargs in steps:
            getattr(machine, step)(**kwargs)
            machine.one_attempt_per_server()
            machine.reachable_server_reconnects()
    finally:
        machine.teardown()
