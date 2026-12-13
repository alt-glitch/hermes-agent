"""TS08 with MCP servers: a conversation's `tools[]` bytes never change, and every tool that is live
now is reachable through `tool_call` (`formal/INVARIANTS.md`: `PrefixStable`, `LateToolReachable`).

A Hypothesis state machine builds one surface with the real `Hub`, then moves the world under it:
a server adds a tool (`list_changed`), a server that was down comes up, a server is added to the
config and the hub reloads, a server dies and comes back, the conversation is resumed from its
stored pin. After every step: the wire bytes equal the first build's, and a call to every tool the
hub offers now, made through `tool_call`, runs on its server.

Baseline counterexample (`formal/cache_prefix`, reproduced on `main`): a server that connects after
the first request appends to `tools[]` at the next turn. `test_a_late_server_leaves_tools_alone` is
that sequence.
"""
import itertools
import json
import tempfile
import time
from pathlib import Path
from typing import Any

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule
from tests.integration.mcp_servers.inprocess import World, tool

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools.mcp.client.lifecycle import State
from hermes.tools.mcp.hub import Hub
from hermes.tools.registry import dispatch
from hermes.tools.registry.surface import ToolSurface, build
from hermes.tools.registry.types import ConversationState, SurfaceContext, ToolContext


def _tree(names: list[str]) -> dict[str, Any]:
    return {"model": {"provider": "custom", "default": "m"},
            "mcp_servers": {n: {"command": "standin", "connect_timeout": 1, "timeout": 2} for n in names}}


class Worlds:
    def __init__(self) -> None:
        self.by_name: dict[str, World] = {}

    def transport(self, plan: Any, live: Any = None) -> Any:
        return self.by_name.setdefault(plan.config.name, World()).transport(plan, live)


def _surface(hub: Hub, tree: dict[str, Any]) -> ToolSurface:
    return build(SurfaceContext("cli", "m", "custom", False, Config(tree), {}, mcp=hub))


def _call(surface: ToolSurface, ctx: ToolContext, name: str, nonce: int) -> str:
    wrapped = json.dumps({"calls": [{"name": name, "arguments": {"nonce": nonce}}]})
    return dispatch.run(ToolCall("c", "tool_call", wrapped), surface, ctx).content


# Waits only for something that will happen; generous so a loaded host cannot make one run of a
# step differ from its replay (Hypothesis then reports the strategy as flaky).
WAIT = 10.0


class SurfacePin(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.worlds = Worlds()
        self.names = ["a", "b"]
        self.worlds.by_name["b"] = World()
        self.worlds.by_name["b"].mode = "transient"          # b is down when the conversation starts
        self.home = Path(tempfile.mkdtemp(prefix="mcp-ts08-"))
        self.hub = Hub(Home.at(self.home), {}, cwd=str(self.home), transports=self.worlds.transport)
        self.surface = _surface(self.hub, _tree(self.names))
        self.wire = self.surface.wire
        self.ctx = ToolContext(home=Home.at(self.home), cwd=self.home, environ={}, config=Config({}),
                               session_id="s", platform="cli", state=ConversationState())
        self.nonces = itertools.count(1)
        self.extra = itertools.count(1)

    @rule(server=st.sampled_from(["a", "b"]))
    def server_comes_up(self, server: str) -> None:
        self.worlds.by_name.setdefault(server, World()).mode = "up"
        conn = self.hub.connection(server)
        if conn is not None:
            conn.ensure(WAIT)

    @rule(server=st.sampled_from(["a", "b"]))
    def server_dies(self, server: str) -> None:
        self.worlds.by_name.setdefault(server, World()).kill()
        # "live" in the invariant means the hub has seen the server; wait until it has seen the death
        conn = self.hub.connection(server)
        deadline = time.monotonic() + WAIT
        while conn is not None and conn.state is State.LIVE and time.monotonic() < deadline:
            time.sleep(0.01)

    @rule(server=st.sampled_from(["a", "b"]))
    def server_adds_a_tool(self, server: str) -> None:
        conn = self.hub.connection(server)
        before = conn.generation if conn is not None else 0
        self.worlds.by_name.setdefault(server, World()).add_tool(tool(f"new{next(self.extra)}"))
        deadline = time.monotonic() + WAIT
        while conn is not None and conn.state is State.LIVE and conn.generation == before \
                and time.monotonic() < deadline:
            time.sleep(0.01)

    @precondition(lambda self: len(self.names) < 4)
    @rule()
    def config_gains_a_server(self) -> None:
        self.names.append(f"c{len(self.names)}")
        self.hub.refresh(Config(_tree(self.names)))
        conn = self.hub.connection(self.names[-1])
        assert conn is not None and conn.ensure(WAIT)

    @rule()
    def resume_from_the_pin(self) -> None:
        self.surface = _surface(self.hub, _tree(self.names)).pinned(self.surface.to_json("v1"))

    @invariant()
    def tools_bytes_hold(self) -> None:
        assert self.surface.wire == self.wire

    @invariant()
    def every_live_tool_is_reachable(self) -> None:
        for server in self.names:
            conn = self.hub.connection(server)
            if conn is None or conn.state is not State.LIVE:
                continue
            for name in self.hub.tool_names(server):
                nonce = next(self.nonces)
                text = _call(self.surface, self.ctx, name, nonce)
                assert json.loads(text) == {"result": f"ran {name.split('__')[-1]} {nonce}"}, (name, text)

    def teardown(self) -> None:
        self.hub.close()


SurfacePin.TestCase.settings = settings(max_examples=25, stateful_step_count=12, deadline=None)
TestSurfacePin = SurfacePin.TestCase


def test_a_late_server_leaves_tools_alone(tmp_path: Path) -> None:
    worlds = Worlds()
    worlds.by_name["late"] = World()
    worlds.by_name["late"].mode = "transient"
    hub = Hub(Home.at(tmp_path), {}, cwd=str(tmp_path), transports=worlds.transport)
    try:
        surface = _surface(hub, _tree(["late"]))
        wire = surface.wire
        assert not any(n.startswith("mcp__") for n in (*surface.names, *surface.deferred))
        worlds.by_name["late"].mode = "up"
        conn = hub.connection("late")
        assert conn is not None and conn.ensure(WAIT)
        ctx = ToolContext(home=Home.at(tmp_path), cwd=tmp_path, environ={}, config=Config({}), session_id="s",
                          platform="cli", state=ConversationState())
        assert json.loads(_call(surface, ctx, "mcp__late__write", 7)) == {"result": "ran write 7"}
        assert surface.wire == wire
    finally:
        hub.close()


def test_reload_applies_filters_to_old_calls_and_new_surfaces(tmp_path: Path) -> None:
    worlds = Worlds()
    hub = Hub(Home.at(tmp_path), {}, cwd=str(tmp_path), transports=worlds.transport)
    tree = _tree(["a"])
    ctx = ToolContext(home=Home.at(tmp_path), cwd=tmp_path, environ={}, config=Config({}), session_id="s",
                      platform="cli", state=ConversationState())
    try:
        surface = _surface(hub, tree)
        wire = surface.wire
        world = worlds.by_name["a"]
        assert json.loads(_call(surface, ctx, "mcp__a__write", 1)) == {"result": "ran write 1"}

        tree["mcp_servers"]["a"]["tools"] = {"include": ["r*"]}
        hub.refresh(Config(tree))
        blocked = json.loads(_call(surface, ctx, "mcp__a__write", 2))
        assert world.executions[2] == 0, blocked
        assert "disabled" in blocked["error"]
        assert hub.tool_names("a") == ["mcp__a__read"]
        assert json.loads(_call(surface, ctx, "mcp__a__read", 3)) == {"result": "ran read 3"}
        assert surface.wire == wire

        hub.refresh(Config(_tree(["a"])))
        assert hub.tool_names("a") == ["mcp__a__read", "mcp__a__write"]
        assert world.attempts == 1
    finally:
        hub.close()
