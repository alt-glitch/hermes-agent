"""The advanced-delegation port at its own interfaces, through the real plugin host: `/delegation` (listing,
switching, `--now`, presets, the refusals), the presets RPC methods the desktop reads, and `hermes delegation
config` without a terminal. The wording is the previous plugin's (hermes-official-plugins@b108680
advanced-delegation/slash.py, cli.py); routing against `main` is in
tests/differential/test_plugins_advanced_delegation_vs_main.py.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from hermes_plugin import RpcCall, RpcError

from hermes.core.home import Home
from hermes.plugins import Plugins
from hermes.plugins.bindings.slash import run as run_command

CONFIG = """\
model:
  provider: openrouter
  default: anthropic/claude-sonnet-4
plugins:
  enabled: [advanced-delegation]
delegation:
  model: helper-model
  backends:
    model_map:
      options:
        - {name: fast, description: Cheap and quick., provider: openrouter, model: google/gemini-3-flash-preview}
        - {name: deep, description: Slow and careful., provider: openrouter, model: anthropic/claude-opus-5}
      default: fast
"""


@pytest.fixture
def home(tmp_path: Path) -> Home:
    root = tmp_path / "home"
    root.mkdir()
    (root / "config.yaml").write_text(CONFIG)
    (root / ".env").write_text("OPENROUTER_API_KEY=sk-or-test-key-0000\n")
    # What `main` installed: the previous-API folder, which the shipped port stands in for.
    previous = root / "plugins" / "advanced-delegation"
    previous.mkdir(parents=True)
    (previous / "plugin.yaml").write_text("name: advanced-delegation\nversion: 1.2.1\nkind: standalone\n")
    return Home.at(root)


def command(home: Home, args: str, session_id: str = "") -> str:
    plugins = Plugins.open(home, {"HOME": str(home.path.parent)})
    try:
        said = run_command(plugins, "delegation", args, session_id=session_id, platform="cli")
    finally:
        plugins.close()
    assert said is not None
    return said


def delegation(home: Home) -> dict:
    return yaml.safe_load((home.path / "config.yaml").read_text())["delegation"]


def test_the_listing_marks_the_saved_mode_and_says_how_to_switch(home: Home) -> None:
    assert command(home, "") == (
        "Delegation mode: Default\n"
        "  1. Default         subagents use delegation.model: helper-model  ← current\n"
        "  2. Model routes    2 routes: fast (default), deep\n"
        "  3. Profile routes  nothing set up yet (`hermes delegation config`)\n"
        "Switch: /delegation <mode> saves it for the next session (/new); /delegation <mode> --now also applies "
        "it to this chat (rebuilds its tools once).")


def test_switching_saves_for_the_next_session_and_refuses_what_cannot_route(home: Home) -> None:
    assert command(home, "profiles") == (
        "Profile routes has nothing set up yet, so the agent would have nothing to pick. Set it up with "
        "`hermes delegation config`, then switch.")
    assert command(home, "bogus") == ("Unknown delegation mode 'bogus'. Usage: /delegation [default | model_map | "
                                      "profile_routes] [--now]")
    assert command(home, "models --later") == ("Unknown option '--later'. Usage: /delegation [default | model_map "
                                               "| profile_routes] [--now]")
    assert command(home, "models --now") == "Not switched: --now requires a session key."
    said = command(home, "2")
    assert said.startswith("Delegation mode: Model routes, saved. It takes effect from the next session (/new)")
    assert said.endswith(" 2 routes: fast (default), deep.")
    assert delegation(home)["backend"] == "model_map"
    assert command(home, "model_map") == ("Delegation mode: Model routes is already saved. Add --now to apply it "
                                          "to this chat (rebuilds its tools once).")
    said = command(home, "default --now", session_id="20261213_000000_abcdef")
    assert said.startswith("Delegation mode: Default, saved and applied to this chat")
    assert said.endswith("delegation.model / delegation.provider apply again.")


def test_presets_round_trip_through_the_rpc_methods_names_only(home: Home) -> None:
    plugins = Plugins.open(home, {"HOME": str(home.path.parent)})
    try:
        entry = plugins.entry("advanced-delegation")
        assert entry is not None and entry.manifest is not None
        handlers = {rpc.method: rpc.handler for rpc in entry.manifest.rpc}
        handle = plugins.activation("advanced-delegation").handle

        def rpc(method: str, params: dict) -> object:
            fn = plugins.activation("advanced-delegation").resolve(handlers[method])
            return fn(params, RpcCall(method=method, plugin=handle))

        assert rpc("presets.list", {}) == {"names": [], "active": ""}
        assert rpc("presets.change", {"action": "save", "name": "everyday"}) == {"names": ["everyday"], "active": ""}
        assert rpc("presets.change", {"action": "use", "name": "everyday"}) == {"names": ["everyday"],
                                                                                "active": "everyday"}
        with pytest.raises(RpcError, match="already exists"):
            rpc("presets.change", {"action": "save", "name": "everyday"})
        with pytest.raises(RpcError, match="unknown field 'extra'"):
            rpc("presets.change", {"action": "save", "name": "x", "extra": 1})
    finally:
        plugins.close()
    saved = delegation(home)
    assert saved["backend"] == "model_map" and saved["backends"]["model_map"]["active_preset"] == "everyday"
    assert command(home, "preset") == ("Model-route presets:\n  1. everyday (current)\nUsage: /delegation preset "
                                       "[NAME] [--now]")


def test_the_editor_refuses_without_a_terminal_and_show_needs_none(home: Home) -> None:
    hermes = Path(sys.executable).parent / "hermes"
    env = dict(os.environ, HERMES_HOME=str(home.path), NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
    edit = subprocess.run([str(hermes), "delegation", "config"], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)
    assert edit.returncode == 1
    assert edit.stderr.startswith("`hermes delegation config` needs an interactive terminal to edit routes.")
    show = subprocess.run([str(hermes), "delegation", "config", "--show"], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)
    assert show.returncode == 0
    assert show.stdout == ("Delegation mode: Default (delegation.backend: default)\n"
                           "  Subagents use delegation.model: helper-model\n")
