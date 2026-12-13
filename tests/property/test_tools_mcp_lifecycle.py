"""TS15: the MCP connection lifecycle: park, revive, breaker and reconnect.

A Hypothesis state machine drives a real `Connection` and the real call path (`_calls.call`)
against an in-process server whose behaviour each step may change: up, refusing transiently,
refusing credentials, or a missing executable; killed while live; dying after it ran a call but
before answering. Invariants after every step:

- at most one transport of the connection is open at any time (one attempt per server);
- a write tool runs at most once per call, whatever died when (never replayed);
- every state change the connection made is a row of `TABLE`;
- a server parked for refused credentials or a broken command is not retried until it is rebuilt;
- liveness: when the server is up, a caller's wake makes a connection that is not parked for
  credentials or config live within the wait (a parked transient one included).

The server is also scheduled against the client (`World.hold`, `World.die_after_listing`), so the
interleavings that failed once in a loaded full run are inputs here. Found that way (2026-12-11):
a rebuild while an attempt was open left the old attempt's server running beside the new one
(`one_transport_at_a_time`), and a server that died between its last handshake answer and the
connection going live left a LIVE connection with a dead session while the connection's hooks ran,
so a call in that window failed twice (`STDIO_DIED_AGAIN`; `test_tools_mcp_surface_pin` saw it
about 1 run in 4). The hook here is slow on purpose, as the hub's schema-cache write is on a busy disk.

Baseline counterexample (`main`, by its design rather than a run): a server parked after its
retries is probed after 300 s, doubling to 3600 s, and a reload does not wake it, so a recovered
server can stay parked for up to an hour. `test_a_recovered_parked_server_is_live_at_the_next_wake`
is that sequence as a fixed example.
"""
import itertools
import json
import tempfile
import threading
import time
from collections.abc import Mapping
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule
from tests.integration.mcp_servers.inprocess import InProcess, World

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.tools.mcp import Hub, calls
from hermes.tools.mcp.client.connection import Connection, Hooks
from hermes.tools.mcp.client.jsonrpc import Closed
from hermes.tools.mcp.client.lifecycle import TABLE, Park, State
from hermes.tools.mcp.config import ServerConfig, Transport
from hermes.tools.registry.types import ConversationState, ToolContext

CONFIG = ServerConfig(name="s", transport=Transport.STDIO, command="standin", timeout=0.5, connect_timeout=0.5)


def _slow_hook(_conn: Connection) -> None:
    time.sleep(0.05)


def _connection(world: World) -> Connection:
    return Connection(CONFIG, environ={}, cwd="/", stderr_log=None, transports=world.transport,
                      hooks=Hooks(changed=_slow_hook))


class Lifecycle(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.world = World()
        self.conn = _connection(self.world)
        self.home = Path(tempfile.mkdtemp(prefix="mcp-ts15-"))
        self.ctx = ToolContext(home=Home.at(self.home), cwd=self.home, environ={}, config=Config({}),
                               session_id="s", platform="cli", state=ConversationState())
        self.breaker = calls.Breaker()
        self.nonces = itertools.count(1)
        self.parked_attempts: int | None = None

    def _route(self) -> calls.Route:
        return calls.Route(CONFIG, self.conn, self.breaker, self.home)

    @rule(mode=st.sampled_from(["up", "up", "transient", "auth", "permanent"]))
    def server_becomes(self, mode: str) -> None:
        self.world.mode = mode

    @rule()
    def server_dies(self) -> None:
        self.world.kill()

    @rule()
    def server_stalls(self) -> None:
        """Schedule: the next handshakes wait at `initialize` (an attempt stays open) until released."""
        self.world.hold()

    @rule()
    def server_answers(self) -> None:
        self.world.release()

    @rule()
    def caller_knocks(self) -> None:
        """A caller asks without waiting: the attempt runs while the next steps happen."""
        self.conn.wake()

    @rule()
    def server_dies_as_it_lists(self) -> None:
        """Schedule: the next handshake gets its last answer and the server dies before the connection
        can go live with it. Then a read call, with the server up again, must reach it."""
        if self.world.mode != "up" or self.world.held or self.conn.life.park not in (None, Park.TRANSIENT):
            return
        self.world.die_after_listing = True
        self.world.kill()
        if self.conn.ensure(3.0):
            self.breaker.reset()             # earlier refused calls may have opened it; this asks of the connection
            nonce = next(self.nonces)
            text = calls.call(calls.Target("s", "read", read_only=True), self._route(), {"nonce": nonce}, self.ctx)
            assert self.world.executions[nonce] == 1, text
        self.world.die_after_listing = False

    @rule()
    def caller_wakes(self) -> None:
        recoverable = self.conn.life.park in (None, Park.TRANSIENT)
        ok = self.conn.ensure(1.0)
        if self.world.mode == "up" and recoverable and not self.world.held:
            assert ok, (self.conn.state, self.conn.life.park, self.conn.error)

    @rule(drop=st.booleans(), read_only=st.booleans())
    def call(self, drop: bool, read_only: bool) -> None:
        nonce = next(self.nonces)
        self.world.drop_next_call = drop
        target = calls.Target("s", "read" if read_only else "write", read_only=read_only)
        text = calls.call(target, self._route(), {"nonce": nonce}, self.ctx)
        self.world.drop_next_call = False
        ran = self.world.executions[nonce]
        assert ran <= 1, (nonce, ran, text)
        if ran == 1 and drop:
            assert json.loads(text).get("outcome_uncertain") is True, text

    @rule()
    def rebuild(self) -> None:
        """What a reload with new credentials or config does: a fresh connection."""
        self.conn.close()
        self.conn = _connection(self.world)
        self.breaker.reset()

    @invariant()
    def one_transport_at_a_time(self) -> None:
        assert self.world.most_alive <= 1

    @invariant()
    def moves_follow_the_table(self) -> None:
        for before, event, after in list(self.conn.life.history):
            assert TABLE[(before, event)] is after

    @invariant()
    def no_retry_storm_while_parked_for_good(self) -> None:
        parked = self.conn.state is State.PARKED and self.conn.life.park in (Park.AUTH, Park.PERMANENT)
        if not parked:
            self.parked_attempts = None
            return
        if self.parked_attempts is None:
            self.parked_attempts = self.world.attempts
        assert self.world.attempts == self.parked_attempts

    def teardown(self) -> None:
        self.world.release()
        self.conn.close()
        deadline = time.monotonic() + 2
        while self.world.alive and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not self.world.alive


Lifecycle.TestCase.settings = settings(max_examples=40, stateful_step_count=25, deadline=None)
TestLifecycle = Lifecycle.TestCase


def test_a_recovered_parked_server_is_live_at_the_next_wake() -> None:
    world = World()
    world.mode = "transient"
    conn = _connection(world)
    try:
        conn.start()
        deadline = time.monotonic() + 10
        while conn.state is not State.PARKED and time.monotonic() < deadline:
            conn.wake()                    # callers keep asking while it fails: the budget runs out
            time.sleep(0.05)
        assert conn.state is State.PARKED and conn.life.park is Park.TRANSIENT
        world.mode = "up"
        assert conn.ensure(1.0), "a parked server that recovered must not wait for its probe timer"
    finally:
        conn.close()


<<<<<<< HEAD
def test_server_lost_with_discovery_reply_never_announces_ready() -> None:
    """The transport can deliver the last handshake response and EOF together."""
    class ClosingServer(InProcess):
        def send(self, message: Mapping[str, object]) -> None:
            if message.get("method") == "tools/list":
                self.push({"jsonrpc": "2.0", "id": message["id"], "result": {"tools": []}})
                self.die()
            else:
                super().send(message)

    world = World()
    ready = []
    hooks = Hooks(server_request=lambda *_: {}, connected=lambda conn: ready.append(conn.generation))
    conn = Connection(CONFIG, environ={}, cwd="/", stderr_log=None, hooks=hooks,
                      transports=lambda _: ClosingServer(world))
    try:
        conn.start()
        conn.settled(5)
        assert world.attempts >= 1
        assert not ready and not conn.life.ever_live
    finally:
        conn.close()


def test_exited_before_write_retries_once_on_a_new_session(tmp_path: Path) -> None:
    """The writer sees a dead child before the reader has reported EOF."""
    class ExitedServer(InProcess):
        def send(self, message: Mapping[str, object]) -> None:
            if message.get("method") == "tools/call":
                raise Closed("child already exited")
            super().send(message)

    world = World()
    conn = Connection(CONFIG, environ={}, cwd="/", stderr_log=None, hooks=Hooks(server_request=lambda *_: {}),
                      transports=lambda _: ExitedServer(world) if world.attempts == 0 else InProcess(world))
    route = calls.Route(CONFIG, conn, calls.Breaker(), tmp_path)
    ctx = ToolContext(home=Home.at(tmp_path), cwd=tmp_path, environ={}, config=Config({}),
                      session_id="s", platform="cli", state=ConversationState())
    try:
        result = calls.call(calls.Target("s", "write"), route, {"nonce": 42}, ctx)
        assert json.loads(result) == {"result": "ran write 42"}
        assert world.executions == {42: 1}
        assert world.attempts == 2
    finally:
        conn.close()


def test_repeated_disconnects_after_discovery_park_until_woken() -> None:
    """Discovery alone never proves the server can actually handle a request (#62212)."""
    world = World()
    conn = _connection(world)
    try:
        # The first five consecutive drops wake the supervisor immediately.
        for _ in range(5):
            assert conn.ensure(5)
            world.kill()
        # Answering a call earns a fresh budget, even for a newly connected server.
        assert conn.ensure(5)
        assert conn.request("ping", None, timeout=2) == {}
        for _ in range(5):
            assert conn.ensure(5)
            world.kill()
            assert conn.state is not State.PARKED
        assert conn.ensure(5)
        world.kill()
        assert conn.state is State.PARKED and conn.life.park is Park.TRANSIENT
        assert not world.alive
        assert conn.ensure(5)
        assert conn.request("ping", None, timeout=2) == {}
    finally:
        conn.close()


def test_reload_during_initialize_closes_the_old_transport_first(tmp_path: Path) -> None:
    """A config change while waiting for initialize must never leave two children alive."""
    started = threading.Event()

    class StalledServer(InProcess):
        def send(self, message: Mapping[str, object]) -> None:
            if message.get("method") == "initialize":
                started.set()  # Leave the RPC unanswered until close.
            else:
                super().send(message)

    def settings_for(command: str) -> Config:
        return Config({"mcp_servers": {"s": {"command": command, "connect_timeout": 10}}})

    world = World()
    hub = Hub(Home.at(tmp_path), {}, transports=lambda cfg: (
        StalledServer(world) if cfg.command == "original" else InProcess(world)))
    try:
        hub.refresh(settings_for("original"))
        assert started.wait(5)
        hub.refresh(settings_for("replacement"))
        conn = hub.connection("s")
        assert conn is not None and conn.ensure(5)
        assert world.most_alive == 1
        assert world.attempts == 2
    finally:
        hub.close()
    assert not world.alive
=======
def test_a_rebuild_while_connecting_leaves_one_server() -> None:
    """The schedule `server_stalls, caller_knocks, rebuild, caller_knocks` as a fixed example: the old
    connection's attempt was still open when the new one started its own (two servers at once)."""
    world = World()
    world.hold()
    old = _connection(world)
    old.wake()
    deadline = time.monotonic() + 5
    while not world.alive and time.monotonic() < deadline:
        time.sleep(0.01)
    old.close()
    new = _connection(world)
    try:
        new.wake()
        deadline = time.monotonic() + 5
        while world.attempts < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert world.most_alive <= 1, world.most_alive
    finally:
        world.release()
        new.close()
>>>>>>> rw-tools
