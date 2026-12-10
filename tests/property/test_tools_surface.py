"""TS08: a conversation's tools[] bytes never change after they are built. Availability flips,
late registrations, deregistrations and callers mutating what they were handed leave a pinned
surface byte-identical; a tool that arrives later is still reachable through ``lookup`` (what
``tool_call`` dispatches) and joins tools[] at the next build.

TS09: toolset selection is set algebra. Effective tools = the union of the enabled toolsets'
closures (None: every toolset; []: none) minus the disabled toolsets' closures. A tool a plugin
registers into a toolset appears only when that toolset is selected.

TS16: a plugin tool's callbacks are isolated. A check, render or handler that raises (SystemExit
included), hangs or returns garbage affects only its own tool: the surface still builds within a
bound, every other tool is unaffected, a call answers with an error result, and each failing
check is reported once.

Formal model ``formal/cache_prefix`` (new design), at the tool layer: a session pinned with
nothing to defer still carries the Tool Search bridge, and every tool the session may use right
now (a core tool whose check turned true, a plugin tool registered late) is either in the pinned
tools[] or dispatched by ``tool_call`` (LateToolReachable), while the pinned bytes never move
(PrefixStable)."""

import json
import logging
import os
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

import tools.registry as registry_module
from tools import surface
from tools.calls import handle_function_call
from tools.registry import registry
from tools.schemas import _clear_tool_defs_cache, get_tool_definitions
from tools.toolsets import TOOLSET_SESSION_PLATFORMS, TOOLSETS, _select_tool_names, bundle_non_core_tools

_PLUGIN_TOOLSET = "ts-prop-plugin"


def _schema(name: str, description: str = "A probe tool.") -> dict:
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": {"x": {"type": "string"}}}}


@pytest.fixture(autouse=True)
def _clean_registry():
    yield
    for spec in list(registry.get_all_entries()):
        if spec.toolset.startswith("ts-prop"):
            registry.deregister(spec.name)


# --- TS08 -------------------------------------------------------------------------------------


class PinnedSurface(RuleBasedStateMachine):
    """A session pins its surface; the world keeps changing underneath it."""

    def __init__(self):
        super().__init__()
        self.flags: dict[str, bool] = {}
        self.pinned = surface.build([_PLUGIN_TOOLSET, "todo"])
        self.wire = bytes(self.pinned.wire)
        self.handed = get_tool_definitions([_PLUGIN_TOOLSET, "todo"], quiet_mode=True)
        self.expected_handed = json.dumps(self.handed, sort_keys=True)

    def _register(self, name: str) -> None:
        self.flags[name] = True
        registry.register(name=name, toolset=_PLUGIN_TOOLSET, schema=_schema(name),
                          handler=lambda args, **kw: json.dumps({"ok": True}),
                          check_fn=lambda n=name: self.flags.get(n, False))

    @rule(n=st.integers(0, 3))
    def register_late(self, n):
        self._register(f"ts_prop_late_{n}")

    @rule(n=st.integers(0, 3))
    def flip(self, n):
        name = f"ts_prop_late_{n}"
        if name in self.flags:
            self.flags[name] = not self.flags[name]

    @rule(n=st.integers(0, 3))
    def deregister(self, n):
        name = f"ts_prop_late_{n}"
        if registry.get_entry(name) is not None:
            registry.deregister(name)
            self.flags.pop(name, None)

    @rule()
    def caller_mutates_what_it_was_handed(self):
        handed = get_tool_definitions([_PLUGIN_TOOLSET, "todo"], quiet_mode=True)
        handed.append({"type": "function", "function": _schema("intruder")})
        if handed and "function" in handed[0]:
            handed[0]["function"]["description"] = "rewritten by a caller"

    @rule()
    def new_session(self):
        self.pinned = surface.build([_PLUGIN_TOOLSET, "todo"])
        self.wire = bytes(self.pinned.wire)

    @precondition(lambda self: any(self.flags.values()))
    @rule()
    def late_tool_is_callable(self):
        live = next(name for name, on in self.flags.items() if on and registry.get_entry(name) is not None)
        assert self.pinned.lookup(live) is not None

    @invariant()
    def pinned_bytes_never_change(self):
        assert self.pinned.wire == self.wire
        assert json.dumps(list(self.pinned.tools), ensure_ascii=False).encode() == self.wire

    @invariant()
    def a_fresh_build_sees_the_current_world(self):
        fresh = surface.build([_PLUGIN_TOOLSET, "todo"], defer=False).names
        live = {n for n, on in self.flags.items() if on and registry.get_entry(n) is not None}
        assert live <= fresh

    def teardown(self):
        for name in list(self.flags):
            if registry.get_entry(name) is not None:
                registry.deregister(name)


PinnedSurface.TestCase.settings = settings(max_examples=30, stateful_step_count=15, deadline=None,
                                           suppress_health_check=[HealthCheck.too_slow])
test_ts08_pinned_surface = PinnedSurface.TestCase


def test_ts08_callers_get_their_own_list():
    first = get_tool_definitions(["todo", "memory"], quiet_mode=True)
    snapshot = json.dumps(first, sort_keys=True)
    first.clear()
    again = get_tool_definitions(["todo", "memory"], quiet_mode=True)
    assert json.dumps(again, sort_keys=True) == snapshot
    again[0]["function"]["description"] = "poisoned"
    assert json.dumps(get_tool_definitions(["todo", "memory"], quiet_mode=True), sort_keys=True) == snapshot


# --- TS09 -------------------------------------------------------------------------------------

# Bundles and postures subtract only their non-core delta when disabled (they re-list core tools).
_PLAIN = sorted(n for n, ts in TOOLSETS.items() if not n.startswith("hermes-") and not ts.get("posture"))
_ALL = sorted(TOOLSETS)


def _closure(name: str, seen: frozenset = frozenset()) -> set[str]:
    if name in seen or name not in TOOLSETS:
        return set()
    tools = set(TOOLSETS[name]["tools"]) | {s.name for s in registry.get_all_entries() if s.toolset == name}
    for included in TOOLSETS[name]["includes"]:
        tools |= _closure(included, seen | {name})
    return tools


def _model(enabled, disabled) -> set[str]:
    if enabled is None:
        names = [n for n in TOOLSETS if n not in TOOLSET_SESSION_PLATFORMS] + [
            s.toolset for s in registry.get_all_entries() if s.toolset not in TOOLSETS]
        chosen = set().union(*(_closure(n) if n in TOOLSETS else
                               {s.name for s in registry.get_all_entries() if s.toolset == n} for n in names))
    else:
        chosen = set().union(*(_closure(n) for n in enabled))
    for name in disabled or ():
        chosen -= bundle_non_core_tools(name) if name.startswith("hermes-") or TOOLSETS[name].get("posture") \
            else _closure(name)
    return chosen


_selection = st.one_of(st.none(), st.just([]), st.lists(st.sampled_from(_ALL), max_size=5, unique=True))


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(enabled=_selection, disabled=st.one_of(st.none(), st.just([]), st.lists(st.sampled_from(_ALL), max_size=3, unique=True)),
       plugin_into=st.one_of(st.none(), st.sampled_from(_PLAIN)))
def test_ts09_selection_is_set_algebra(monkeypatch, enabled, disabled, plugin_into):
    monkeypatch.delenv("HERMES_KANBAN_TASK", raising=False)
    if plugin_into is not None:
        registry.register(name="ts_prop_plugin_tool", toolset=plugin_into, schema=_schema("ts_prop_plugin_tool"),
                          handler=lambda args, **kw: "{}")
    try:
        got = _select_tool_names(enabled, disabled, quiet_mode=True)
        assert got == _model(enabled, disabled)
        if enabled == []:
            assert got == set()
        if plugin_into is not None and enabled is not None:
            selected = any(plugin_into in _toolset_and_includes(e) for e in enabled)
            assert ("ts_prop_plugin_tool" in got) == (selected and "ts_prop_plugin_tool" in _model(enabled, disabled))
    finally:
        if registry.get_entry("ts_prop_plugin_tool") is not None:
            registry.deregister("ts_prop_plugin_tool")


def _toolset_and_includes(name: str, seen: frozenset = frozenset()) -> set[str]:
    if name in seen or name not in TOOLSETS:
        return set()
    out = {name}
    for included in TOOLSETS[name]["includes"]:
        out |= _toolset_and_includes(included, seen | {name})
    return out


# --- TS16 -------------------------------------------------------------------------------------


def _hang():
    time.sleep(3600)


class _Garbage:
    def __bool__(self):
        raise ValueError("no truth value")


_CHECKS = {
    "ok": lambda: True, "off": lambda: False, "raise": lambda: 1 / 0,
    "exit": lambda: (_ for _ in ()).throw(SystemExit(3)), "garbage": _Garbage, "hang": _hang,
}
_OVERRIDES = {
    "none": None, "ok": lambda: {"description": "Rendered."}, "raise": lambda: 1 / 0,
    "exit": lambda: (_ for _ in ()).throw(SystemExit(4)), "garbage": lambda: ["not", "a", "dict"],
}
_HANDLERS = {
    "ok": lambda args, **kw: json.dumps({"ok": True}), "raise": lambda args, **kw: 1 / 0,
    "exit": lambda args, **kw: (_ for _ in ()).throw(SystemExit(5)), "garbage": lambda args, **kw: object(),
}
def _fresh(fn):
    def call(*args, **kwargs):
        return fn(*args, **kwargs)
    return call


_plugin = st.tuples(st.sampled_from(sorted(_CHECKS)), st.sampled_from(sorted(_OVERRIDES)), st.sampled_from(sorted(_HANDLERS)))


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(plugins=st.lists(_plugin, min_size=1, max_size=5))
def test_ts16_plugin_callbacks_are_isolated(monkeypatch, caplog, plugins):
    monkeypatch.setattr(registry_module, "CHECK_DEADLINE_SECONDS", 0.2)
    names = [f"ts_prop_isolated_{i}" for i in range(len(plugins))]
    for name, (check, override, handler) in zip(names, plugins):
        # Fresh callables per example: a hung check stays parked for its own callable only.
        registry.register(name=name, toolset="ts-prop-isolated", schema=_schema(name),
                          handler=_fresh(_HANDLERS[handler]), check_fn=_fresh(_CHECKS[check]),
                          dynamic_schema_overrides=None if override == "none" else _fresh(_OVERRIDES[override]))
    try:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="tools.registry"):
            started = time.monotonic()
            first = surface.build(["ts-prop-isolated", "todo"], defer=False)
            second = surface.build(["ts-prop-isolated", "todo"], defer=False)
            assert time.monotonic() - started < 0.2 * len(plugins) + 5
        assert "todo_list" in first.names and first.names == second.names
        for name, (check, override, handler) in zip(names, plugins):
            assert (name in first.names) == (check == "ok")
            if check != "ok":
                continue
            served = next(t["function"] for t in first.tools if t["function"]["name"] == name)
            assert served["description"] == ("Rendered." if override == "ok" else "A probe tool.")
            result = registry.dispatch(name, {"x": "y"})
            assert isinstance(result, str)
            assert ("error" in json.loads(result)) == (handler != "ok")
        failing = [r for r in caplog.records if "availability check" in r.getMessage()]
        assert len(failing) <= sum(1 for c, _, _ in plugins if c not in ("ok", "off"))
    finally:
        for name in names:
            if registry.get_entry(name) is not None:
                registry.deregister(name)


# --- formal/cache_prefix: PrefixStable and LateToolReachable ----------------------------------

# cronjob_manage is a core tool whose check reads these at every build; with all unset it is off.
# Deferred by default; ``tools.tool_search.defer: []`` makes it a direct (never deferred) core tool.
_PRESENCE = ("HERMES_INTERACTIVE", "HERMES_GATEWAY_SESSION", "HERMES_EXEC_ASK", "HERMES_CRON_SESSION")
_LATE_SESSION = ["todo", "cronjob", _PLUGIN_TOOLSET]
_LATE_ARGS = {"cronjob_manage": {"action": "list"}}
_AGENT_LOOP = {"todo_list", "memory", "session_search", "delegate_task"}  # the loop runs these, not the registry


def _bridge(name: str, args: dict, pinned) -> dict:
    return json.loads(handle_function_call(name, args, enabled_tools=sorted(pinned.names), enabled_toolsets=_LATE_SESSION))


class LateTools(RuleBasedStateMachine):
    """Pinned with nothing to defer; then a core tool's check turns true and plugin tools come
    and go. The pinned bytes hold and every live tool is pinned or reachable through the bridge."""

    def __init__(self):
        super().__init__()
        self.saved_env = {k: os.environ.pop(k) for k in _PRESENCE if k in os.environ}
        self.config = Path(os.environ["HERMES_HOME"]) / "config.yaml"
        self.saved_config = self.config.read_text() if self.config.exists() else None
        self.flags: dict[str, bool] = {}

    @initialize(direct_core=st.booleans())
    def pin(self, direct_core):
        self.config.write_text(json.dumps({"tools": {"tool_search": {"defer": []}}}) if direct_core else "{}")
        _clear_tool_defs_cache()
        self.pinned = surface.build(_LATE_SESSION)
        self.wire = bytes(self.pinned.wire)

    def _register(self, name: str) -> None:
        self.flags[name] = True
        registry.register(name=name, toolset=_PLUGIN_TOOLSET, schema=_schema(name),
                          handler=lambda args, **kw: json.dumps({"ok": True}),
                          check_fn=lambda n=name: self.flags.get(n, False))

    @rule(on=st.booleans())
    def core_check_flips(self, on):
        if on:
            os.environ["HERMES_INTERACTIVE"] = "1"
        else:
            os.environ.pop("HERMES_INTERACTIVE", None)
        _clear_tool_defs_cache()  # the clock passes the definitions memo

    @rule(n=st.integers(0, 2))
    def plugin_tool_registers(self, n):
        self._register(f"ts_prop_late_tool_{n}")

    @rule(n=st.integers(0, 2))
    def plugin_check_flips(self, n):
        name = f"ts_prop_late_tool_{n}"
        if name in self.flags:
            self.flags[name] = not self.flags[name]
            _clear_tool_defs_cache()

    @rule(n=st.integers(0, 2))
    def plugin_tool_leaves(self, n):
        name = f"ts_prop_late_tool_{n}"
        if registry.get_entry(name) is not None:
            registry.deregister(name)
            self.flags.pop(name, None)

    @invariant()
    def prefix_stable(self):
        assert self.pinned.wire == self.wire

    @invariant()
    def late_tool_reachable(self):
        live = surface.build(_LATE_SESSION, defer=False).names
        for name in sorted(live - self.pinned.names):
            assert "tool_call" in self.pinned.names, f"{name} is available but this session has no tool_call"
            described = _bridge("tool_describe", {"names": [name]}, self.pinned)
            assert name in described.get("tools", {}), f"tool_describe({name}) -> {described}"
            if name in _AGENT_LOOP:
                continue
            called = _bridge("tool_call", {"calls": [{"name": name, "arguments": _LATE_ARGS.get(name, {})}]}, self.pinned)
            assert not (isinstance(called, dict) and called.get("error")), f"tool_call({name}) -> {called}"

    def teardown(self):
        for name in list(self.flags):
            if registry.get_entry(name) is not None:
                registry.deregister(name)
        for key in _PRESENCE:
            os.environ.pop(key, None)
        os.environ.update(self.saved_env)
        if self.saved_config is None:
            self.config.unlink(missing_ok=True)
        else:
            self.config.write_text(self.saved_config)
        _clear_tool_defs_cache()


LateTools.TestCase.settings = settings(max_examples=30, stateful_step_count=10, deadline=None,
                                       suppress_health_check=[HealthCheck.too_slow])
test_cache_prefix_late_tools = LateTools.TestCase
