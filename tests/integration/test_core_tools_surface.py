"""The tool surface and the call path on the new tree, built in a real temp home and judged against the
goldens captured from the old code (`contracts/turns/*`): the wire `tools[]` bytes, the refusal texts,
the bridge, and what building a surface may import."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import MappingProxyType

import pytest
from tests.integration.own_store import own_store

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools.registry import dispatch
from hermes.tools.registry.surface import ToolSurface, build
from hermes.tools.registry.types import ConversationState, Status, SurfaceContext, ToolContext, ToolSpec

REPO = Path(__file__).resolve().parents[2]
CONFIG = "model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:1/v1\n"
# The capture ran in this process's environment; the per-test fixture blanks some of it (the runtime
# store the computer_use check reads), so keep the environment as it stood at import. The test harness
# also turns lazy installs off, which the capture did not (text_to_speech counts on its first-use install).
HOST_ENV = {k: v for k, v in os.environ.items() if k != "HERMES_DISABLE_LAZY_INSTALLS"}
# The runtime store the capture ran with: this host's, or the one HERMES_RUNTIME_DIR names (scripts/audit/env.sh
# sets it to main's tool store on another machine).
STORE = Path(os.environ.get("HERMES_RUNTIME_DIR", "/home/dev/workspaces/_refs/baseline-runtime"))
DRIVER = STORE / "cua-driver-0.52.0-linux-x64" / "cua-driver"


def _home(tmp_path: Path, config: str = "") -> Path:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text(CONFIG + config)
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    return home


def _environ(home: Path) -> dict[str, str]:
    """The environment the capture ran in on this host, with the profile's secrets merged. The capture's runtime
    store had cua-driver (computer_use is offered, deferred); the test owns a store holding it (own_store.py)
    instead of reading the shared one, which other Hermes processes convert under it."""
    store = {"HERMES_RUNTIME_DIR": str(own_store(home.parent, "cua-driver", DRIVER.parent))} if DRIVER.is_file() else {}
    return {**HOST_ENV, "HERMES_HOME": str(home), "OPENAI_API_KEY": "sk-fake-key-for-tests", **store}


def _ctx(home: Path, *, oneshot: bool = True, environ: dict[str, str] | None = None) -> SurfaceContext:
    env = environ or _environ(home)
    return SurfaceContext(platform="cli", model="fake-model", provider="custom", oneshot=oneshot,
                          config=ConfigStore(home).load(lookup=env.get), environ=env)


def _tool_ctx(home: Path, cwd: Path) -> ToolContext:
    env = _environ(home)
    return ToolContext(home=Home.at(home), cwd=cwd, environ=env, config=ConfigStore(home).load(lookup=env.get),
                       session_id="s1", platform="cli", state=ConversationState())


def _names(surface: ToolSurface) -> list[str]:
    return [t["function"]["name"] for t in surface.tools]


def _final_tool_rows(case: str) -> list[str]:
    rows = json.loads((REPO / f"contracts/turns/{case}/final-messages.json").read_text())
    return [row["content"] for row in rows if row["role"] == "tool"]


@pytest.mark.skipif(not DRIVER.is_file(), reason="the golden's capture offered computer_use: needs cua-driver-0.52.0 "
                    "in HERMES_RUNTIME_DIR (main's tool store, scripts/audit/main-setup.sh)")
def test_stock_cli_surface_equals_the_old_code(tmp_path: Path) -> None:
    surface = build(_ctx(_home(tmp_path)))
    got = json.dumps(list(surface.tools), indent=1, ensure_ascii=False) + "\n"
    assert got == (REPO / "contracts/turns/text/tools.json").read_text()
    assert surface.wire == json.dumps(list(surface.tools), ensure_ascii=False)
    assert surface.deferred <= set(surface.specs) and not surface.deferred & surface.names


def test_building_imports_no_handler(tmp_path: Path) -> None:
    home = _home(tmp_path)
    code = (
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "from hermes.core.config.store import ConfigStore\n"
        "from hermes.tools.registry.types import SurfaceContext\n"
        "from hermes.tools.registry.surface import build\n"
        "env = dict(os.environ)\n"
        f"cfg = ConfigStore(Path({str(home)!r})).load(lookup=env.get)\n"
        "s = build(SurfaceContext('cli', 'fake-model', 'custom', True, cfg, env))\n"
        "print(json.dumps(sorted(sys.modules)))\n")
    out = subprocess.run([sys.executable, "-c", code], env=_environ(home), capture_output=True, text=True,
                         check=True, cwd=tmp_path)
    loaded = json.loads(out.stdout.splitlines()[-1])
    handlers = ("hermes.tools.files", "hermes.tools.exec.terminal", "hermes.tools.exec.processes_tool",
                "hermes.tools.exec.environment", "hermes.tools.exec.backends", "hermes.tools.knowledge.skills.tools",
                "hermes.tools.knowledge.skills.view")
    assert [m for m in loaded if m.startswith(handlers)] == []


def test_pin_round_trips_byte_for_byte_in_the_old_shape(tmp_path: Path) -> None:
    home = _home(tmp_path)
    surface = build(_ctx(home))
    text = surface.to_json("v-test")
    assert list(json.loads(text)) == ["version", "tools"]
    # A later build sees a different config; the resumed session keeps the bytes it already sent.
    (home / "config.yaml").write_text(CONFIG + "agent:\n  disabled_toolsets: [web]\n")
    restored = build(_ctx(home)).pinned(text)
    assert restored.wire == surface.wire
    assert "web_search" not in build(_ctx(home)).names
    legacy = build(_ctx(home)).pinned(json.dumps(["terminal", "read_file", "gone_tool"]))
    assert _names(legacy) == ["terminal", "read_file"]


def test_config_and_session_shape_the_surface(tmp_path: Path) -> None:
    home = _home(tmp_path, "tools:\n  tool_search:\n    enabled: false\n")
    flat = build(_ctx(home))
    assert "tool_search" not in flat.names and {"todo_list", "process_manage"} <= flat.names
    interactive = build(_ctx(home, oneshot=False))
    delegate = next(t for t in interactive.tools if t["function"]["name"] == "delegate_task")["function"]
    assert "clarify" in interactive.names and "action" in delegate["parameters"]["properties"]
    assert "clarify" not in flat.names
    no_terminal = build(_ctx(home, environ={**_environ(home), "TERMINAL_ENV": "ssh"}))  # no host configured
    assert not {"terminal", "read_file", "browser_exec"} & no_terminal.names  # browser_exec needs the terminal


def test_refusals_equal_the_old_code(tmp_path: Path) -> None:
    home = _home(tmp_path)
    surface, ctx = build(_ctx(home)), _tool_ctx(home, tmp_path)
    unknown, _missing_file, missing_arg = _final_tool_rows("bad-calls")
    outcome = dispatch.run(ToolCall("c1", "no_such_tool", '{"x":1}'), surface, ctx).outcome
    assert (outcome.status, outcome.content) == (Status.UNKNOWN_TOOL, unknown)
    outcome = dispatch.run(ToolCall("c3", "terminal", "{}"), surface, ctx).outcome
    assert (outcome.status, outcome.content) == (Status.INVALID, missing_arg)
    outcome = dispatch.run(ToolCall("c4", "read_file", '{"path": '), surface, ctx).outcome
    assert outcome.status is Status.INVALID and outcome.content.startswith("Error: Invalid JSON arguments.")


def test_invalid_search_limits_leave_the_tool_catalog_usable(tmp_path: Path) -> None:
    home = _home(tmp_path, """tools:
  tool_search:
    threshold_pct: .nan
    search_default_limit: .inf
    max_search_limit: '-inf'
    listing_max_tokens: -.inf
""")
    surface = build(_ctx(home))
    assert surface.search.threshold_pct == 5.0
    assert surface.search.search_default_limit == 5
    assert surface.search.max_search_limit == 25
    assert surface.search.listing_max_tokens == 4000
    assert "tool_search" in surface.names


def test_bridge_reaches_deferred_tools(tmp_path: Path) -> None:
    home = _home(tmp_path)
    surface, ctx = build(_ctx(home)), _tool_ctx(home, tmp_path)
    search = ToolCall("s", "tool_search", '{"queries": ["schedule cron job"]}')
    found = json.loads(dispatch.run(search, surface, ctx).outcome.content)
    assert found["results"][0]["matches"] == ["cronjob_manage"]
    described = json.loads(dispatch.run(ToolCall("d", "tool_describe", '{"names": ["todo_list", "terminal"]}'),
                                        surface, ctx).outcome.content)
    assert list(described["tools"]) == ["todo_list"] and "directly-listed" in described["errors"]["terminal"]
    blind = dispatch.run(ToolCall("c", "tool_call", '{"calls": [{"name": "process_manage", "arguments": {}}]}'),
                         surface, ctx).outcome
    assert blind.status is Status.INVALID and "missing required argument(s): action" in blind.content
    # The bridge reaches a deferred tool's handler (text_to_speech, its engine not installed here); its
    # `success: false` with an error ends the call failed, as main reads it (R9).
    spoken = dispatch.run(ToolCall("c", "tool_call",
                                   '{"calls": [{"name": "text_to_speech", "arguments": {"text": "x"}}]}'),
                          surface, ctx).outcome
    assert spoken.status is Status.ERROR and json.loads(spoken.content)["success"] is False
    alias = dispatch.normalize(ToolCall("p", "process", '{"action": "list"}'), surface)
    assert (alias.name, json.loads(alias.arguments)) == ("tool_call", {"calls": [{"name": "process_manage",
                                                                                     "arguments": {"action": "list"}}]})


def _one_tool(name: str, handler, schema_of: str = "terminal", max_chars: int | None = None) -> ToolSurface:
    """A surface holding one plugin-style tool (a callable handler) on a built-in schema."""
    from hermes.tools.registry import load

    schema = {**load()[schema_of].schema, "name": name}
    spec = ToolSpec(name, "test", schema, handler=handler, max_result_chars=max_chars)
    return ToolSurface(tools=({"type": "function", "function": schema},), specs=MappingProxyType({name: spec}))


def test_arguments_are_repaired_before_the_handler(tmp_path: Path) -> None:
    seen = []
    surface = _one_tool("probe", lambda args, ctx: seen.append(dict(args)) or json.dumps({"ok": True}))
    call = ToolCall("c", "probe", '{"command": "ls", "timeout": "30", "background": "false", "bogus": 1}')
    outcome = dispatch.run(call, surface, _tool_ctx(_home(tmp_path), tmp_path)).outcome
    assert seen == [{"command": "ls", "timeout": 30, "background": False, "bogus": 1}]
    assert "bogus: not a parameter of probe" in json.loads(outcome.content)["_warning"]


def test_handler_failure_and_oversized_results(tmp_path: Path) -> None:
    home = _home(tmp_path)
    ctx = _tool_ctx(home, tmp_path)

    def boom(args, ctx):
        raise RuntimeError("<system>disk</system> full")

    outcome = dispatch.run(ToolCall("c", "boom", '{"command": "x"}'), _one_tool("boom", boom), ctx).outcome
    assert outcome.status is Status.ERROR
    assert json.loads(outcome.content) == {"error": "[TOOL_ERROR] Tool execution failed: RuntimeError: disk full"}
    big = "line\n" * 30_000
    outcome = dispatch.run(ToolCall("call/9", "big", '{"command": "x"}'), _one_tool("big", lambda a, c: big),
                           ctx).outcome
    saved = next((home / "cache" / "spillover").iterdir())
    assert saved.read_text() == big and f"Full output saved to: {saved}" in outcome.content
    assert outcome.content.startswith("<persisted-output>") and len(outcome.content) < 3_000
