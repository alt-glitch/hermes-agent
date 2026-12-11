"""TS09: toolset composition is set algebra.

- A session's tools are the union of what its enabled toolsets grant minus the union of what its
  disabled ones grant, subtracted last; `None` (every toolset) and `[]` (none) are different selections.
  Checked on generated tables: toolset DAGs with cycles and diamonds, tools registered into existing
  toolsets, unknown names.
- Disabling a platform bundle removes only its own non-core tools; disabling a toolset never removes a
  tool it does not grant (`search` never strips web_extract).
- A plugin registering into a declared toolset never turns that toolset on for a platform whose saved
  list left it out (14c58b599d), and spec rows registering extra tools into a toolset never change which
  toolsets a platform infers.
- An explicitly empty `platform_toolsets.<platform>` is no toolsets and no MCP server (b4969d8e2d,
  c5211e4cc3); a saved list naming a server, even a disabled one, adds no other server (96eae3542e).
- `hermes tools enable|disable X` then reading the platform back gives the set before with X added or
  removed (173a5c6290: a saved composite no longer re-enables what was unchecked).
"""

import json
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, assume, example, given, settings
from hypothesis import strategies as st

from hermes.core.config import layers
from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import parse
from hermes.tools.toolsets import CORE_TOOLS, PluginToolset, Table, Toolset, change, platform_toolsets

SHIPPED = Table.load()
TOOLS = [f"x{i}" for i in range(8)]
NAMES = [f"t{i}" for i in range(6)]


@st.composite
def tables(draw: st.DrawFn) -> Table:
    rows = {name: Toolset("", tuple(draw(st.lists(st.sampled_from(TOOLS), max_size=4, unique=True))),
                          tuple(draw(st.lists(st.sampled_from(NAMES), max_size=3, unique=True))))
            for name in NAMES}
    registered = draw(st.lists(st.tuples(st.sampled_from([*NAMES, "r0"]), st.sampled_from([*TOOLS, "y0"])),
                               max_size=4))
    return Table(core=(), toolsets=rows, retired={}, legacy={}, configurable=(), config_only=frozenset(),
                 default_off=frozenset(), restrictions={}, platforms={}, gateway_platforms=frozenset(),
                 registered=dict(_group(registered)))


def _group(pairs: list[tuple[str, str]]) -> dict[str, tuple[str, ...]]:
    out: dict[str, list[str]] = {}
    for toolset, tool in pairs:
        out.setdefault(toolset, []).append(tool)
    return {k: tuple(v) for k, v in out.items()}


def _closure(table: Table, name: str) -> set[str]:
    """The model: every tool reachable from *name* through includes (live view), each node once."""
    seen, stack, tools = set(), [name], set()
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        row = table.toolsets.get(node)
        tools |= set(table.registered.get(node, ()))
        if row is not None:
            tools |= set(row.tools)
            stack += row.includes
    return tools


lists = st.lists(st.sampled_from([*NAMES, "r0", "unknown"]), max_size=4)


@given(tables(), st.one_of(st.none(), lists), lists)
@settings(max_examples=400, deadline=None)
def test_selection_is_union_minus_union(table: Table, enabled: list[str] | None, disabled: list[str]) -> None:
    names = table.names() if enabled is None else [n for n in enabled if table.known(n)]
    granted = set().union(*(_closure(table, n) for n in names))
    removed = set().union(*(_closure(table, n) for n in disabled if table.known(n)))
    assert table.select(enabled, disabled) == granted - removed
    assert table.select([], disabled) == frozenset()


bundles = st.sampled_from([n for n in SHIPPED.toolsets if n.startswith("hermes-")] + ["coding"])
shipped_names = st.lists(st.sampled_from(sorted(SHIPPED.toolsets)), max_size=5)


@given(shipped_names, bundles)
@settings(max_examples=200, deadline=None)
@example(["hermes-cli"], "hermes-discord")
def test_disabling_a_bundle_keeps_the_core_tools(enabled: list[str], bundle: str) -> None:
    before = SHIPPED.select(enabled)
    after = SHIPPED.select(enabled, [bundle])
    assert before & set(CORE_TOOLS) <= after
    assert before - after <= SHIPPED.resolve(bundle) - set(CORE_TOOLS)


@given(shipped_names, st.lists(st.sampled_from(sorted(SHIPPED.toolsets)), max_size=3))
@settings(max_examples=200, deadline=None)
@example(["web", "browser"], ["search"])
def test_disabling_removes_only_what_the_disabled_toolsets_grant(enabled: list[str], disabled: list[str]) -> None:
    removed = set().union(*(SHIPPED.grants(n, disable=True) or frozenset() for n in disabled))
    assert SHIPPED.select(enabled) - removed == SHIPPED.select(enabled, disabled)


# --- the platform layer, on the shipped table ------------------------------------------------------

CONFIGURABLE = sorted(SHIPPED.configurable_keys)
PLATFORMS = ["cli", "telegram", "discord", "webhook", "api_server", "cron", "irc"]
SERVERS = {"on1": {"command": "a"}, "on2": {"command": "b"}, "off1": {"command": "c", "enabled": False}}


@st.composite
def configs(draw: st.DrawFn, *, disabled: bool = True, legacy: bool = True) -> dict[str, Any]:
    extra = ["hermes-cli", "a2a", "on1", "off1", "mcp-on2", "no_mcp", "foo"] + (["hermes"] if legacy else [])
    saved = st.lists(st.sampled_from([*CONFIGURABLE, *extra]), max_size=6)
    config: dict[str, Any] = {"mcp_servers": SERVERS}
    rows = draw(st.dictionaries(st.sampled_from(PLATFORMS), st.one_of(saved, saved.map(json.dumps)), max_size=3))
    if rows:
        config["platform_toolsets"] = rows
    if disabled and draw(st.booleans()):
        config["agent"] = {"disabled_toolsets": draw(st.lists(st.sampled_from([*CONFIGURABLE, "search"]), max_size=2))}
    if draw(st.booleans()):
        config["toolsets"] = ["kanban"]
    return config


@given(configs(disabled=False), st.sampled_from(PLATFORMS), st.sampled_from(CONFIGURABLE),
       st.lists(st.sampled_from([*TOOLS, "plug"]), min_size=1, max_size=2))
@settings(max_examples=300, deadline=None)
@example({"mcp_servers": SERVERS, "platform_toolsets": {"cli": ["terminal"]}}, "cli", "web", ["plug"])
def test_a_registered_tool_never_turns_its_toolset_on(config: dict[str, Any], platform: str, toolset: str,
                                                      tools: list[str]) -> None:
    plugged = Table.load(registered=[(toolset, t) for t in tools],
                         plugins=[*SHIPPED.plugins, PluginToolset(toolset, toolset, tuple(tools))])
    assert platform_toolsets(plugged, config, platform) == platform_toolsets(SHIPPED, config, platform)


@given(configs(), st.sampled_from(PLATFORMS))
@settings(max_examples=300, deadline=None)
@example({"mcp_servers": SERVERS, "platform_toolsets": {"cli": []}}, "cli")
@example({"mcp_servers": SERVERS, "platform_toolsets": {"cli": ["terminal", "off1"]}}, "cli")
def test_saved_lists_are_tri_state(config: dict[str, Any], platform: str) -> None:
    got = platform_toolsets(SHIPPED, config, platform)
    saved = (config.get("platform_toolsets") or {}).get(platform)
    names = json.loads(saved) if isinstance(saved, str) else saved
    if names == []:
        assert got == frozenset()
    named = {n.removeprefix("mcp-") for n in names or ()} & set(SERVERS)
    if named:
        assert got & set(SERVERS) <= named


# `main` keeps the legacy `hermes` composite in a saved list it rewrites, and that composite brings an
# unchecked toolset back (`{api_server: [hermes]}`, then `disable browser`: browser stays on). This build
# matches `main` there (listed for the operator), so the round trip is checked without it. Saving also
# clears the `no_mcp` sentinel (main: "saving from the picker is consent to clear it"), so a saved list
# holding it is left out too, whether saved as a list or as the list-literal string both read as that list
# (`test_tools_toolsets_vs_main.py::test_a_saved_list_written_as_a_string_loses_its_no_mcp_sentinel_as_in_main`).
def _listed(saved: object) -> object:
    """A saved row as both sides read it: a list-literal string is that list."""
    if isinstance(saved, str):
        try:
            return json.loads(saved)
        except ValueError:
            return saved
    return saved


@given(configs(disabled=False, legacy=False), st.sampled_from(PLATFORMS[:6]), st.sampled_from(CONFIGURABLE),
       st.booleans())
@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@example({"mcp_servers": SERVERS, "platform_toolsets": {"cli": ["hermes-cli", "on1"]}}, "cli", "web", False)
def test_enable_and_disable_round_trip(tmp_path: Path, config: dict[str, Any], platform: str, toolset: str,
                                       enable: bool) -> None:
    saved = (config.get("platform_toolsets") or {}).get(platform)
    assume(not (isinstance(names := _listed(saved), list) and "no_mcp" in names))
    home = Path(tempfile.mkdtemp(dir=tmp_path))
    (home / "config.yaml").write_text(json.dumps(config) + "\n")
    before = platform_toolsets(SHIPPED, layers.user_layer(config), platform, include_default_mcp=False)
    change(ConfigStore(home), SHIPPED, platform, [toolset], enable=enable)
    after = platform_toolsets(SHIPPED, layers.user_layer(parse((home / "config.yaml").read_text())), platform,
                              include_default_mcp=False)
    if not SHIPPED.allowed(toolset, platform):
        assert after == before
    else:
        assert after == (before | {toolset} if enable else before - {toolset})
