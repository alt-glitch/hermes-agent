"""Toolsets through a real profile home: the session selection a surface build makes (desktop and TUI
fold-ins, gated toolsets, one-shot runs, xAI credentials) and `hermes tools enable|disable|list` writing
and reading config.yaml. `main`'s side of the same inputs is `tests/differential/test_tools_toolsets_vs_main.py`."""

import json
from pathlib import Path
from typing import Any

from hermes.core.config.store import ConfigStore
from hermes.tools import SurfaceContext, ToolSpec
from hermes.tools.mcp.hub import Offer
from hermes.tools.registry import select
from hermes.tools.registry.surface import build
from hermes.tools.toolsets import Facts, Table, change, list_text, platform_toolsets, summary_text

TABLE = Table.load()


def test_toolset_report_counts_late_mcp_aliases_without_changing_the_wire(tmp_path: Path) -> None:
    home = _home(tmp_path, {})
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(home)}
    before = ToolSpec("lookup", "mcp-reference", {"description": "Look up an entry"})
    later = ToolSpec("read_page", "mcp-reference", {"description": "Read an entry"})
    overlapping = ToolSpec("remote_web", "mcp-web", {"description": "Another web tool"})
    discovered = [before]

    class Hub:
        def offer(self, *args: object) -> Offer:
            return Offer((before,), lambda: tuple(discovered))

    surface = build(SurfaceContext(platform="desktop", model="m", provider="p", oneshot=False, mcp=Hub(),
                                   config=ConfigStore(home).load(lookup=env.get), environ=env))
    wire = surface.wire
    initial = surface.selected_toolsets()
    assert initial and initial.table.resolve("reference") == {"lookup"}
    discovered.extend((later, overlapping))
    report = surface.selected_toolsets()
    assert report and report.enabled and {"catalog", "desktop_ui", "project"} <= report.enabled
    assert report.table.names().count("reference") == 1 and "mcp-reference" not in report.table.names()
    assert report.table.description("reference") == "MCP server 'reference' tools"
    assert report.table.resolve("reference") == {"lookup", "read_page"}
    assert report.table.resolve("web") == TABLE.resolve("web") | {"remote_web"}
    assert report.table.description("web") == TABLE.description("web")
    assert initial.table.resolve("reference") == {"lookup"}
    assert surface.wire == wire and "read_page" not in wire


def _home(tmp_path: Path, config: dict[str, Any]) -> Path:
    home = tmp_path / ".hermes"
    home.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(json.dumps(config) + "\n")
    return home


def _tools(tmp_path: Path, platform: str, config: dict[str, Any], **kw: Any) -> frozenset[str]:
    home = _home(tmp_path, config)
    environ = {"HOME": str(tmp_path), "HERMES_HOME": str(home)}
    return select(SurfaceContext(platform=platform, model="m", provider="p", oneshot=kw.pop("oneshot", False),
                                 config=ConfigStore(home).load(lookup=environ.get), environ=environ, **kw))


def test_the_desktop_folds_in_its_client_toolsets_and_the_tui_only_projects(tmp_path: Path) -> None:
    desktop = _tools(tmp_path, "desktop", {})
    assert {"react_to_message", "desktop_project", "manage_catalog", "read_terminal"} <= desktop
    assert "setup_beat" not in desktop  # onboarding chats fold it in themselves
    tui = _tools(tmp_path, "tui", {})
    assert "desktop_project" in tui and not tui & {"react_to_message", "manage_catalog"}
    assert not _tools(tmp_path, "cli", {}) & {"desktop_project", "react_to_message", "manage_catalog"}


def test_disabled_toolsets_reach_the_fold_in_except_the_desktop_surface_itself(tmp_path: Path) -> None:
    tools = _tools(tmp_path, "desktop", {"agent": {"disabled_toolsets": ["project", "desktop_ui"]}})
    assert "desktop_project" not in tools and "react_to_message" not in tools  # desktop_ui still subtracted last
    assert "manage_catalog" in tools


def test_an_explicit_empty_list_is_no_tools_and_an_absent_one_is_the_default(tmp_path: Path) -> None:
    assert _tools(tmp_path, "desktop", {"platform_toolsets": {"cli": []}}) == frozenset()
    assert _tools(tmp_path, "telegram", {"platform_toolsets": {"telegram": []}}) == frozenset()
    assert "terminal" in _tools(tmp_path, "telegram", {"platform_toolsets": {"cli": []}})


def test_a_session_list_and_a_one_shot_run(tmp_path: Path) -> None:
    assert _tools(tmp_path, "cron", {}, enabled_toolsets=("web", "clarify")) == {"web_search", "web_extract",
                                                                                  "clarify"}
    assert "clarify" not in _tools(tmp_path, "cli", {}, oneshot=True)
    assert "manage_catalog" not in _tools(tmp_path, "cli", {}, enabled_toolsets=("all",))


def test_xai_credentials_turn_x_search_on_only_without_a_saved_list(tmp_path: Path) -> None:
    home = _home(tmp_path, {})
    (home / "auth.json").write_text(json.dumps(
        {"providers": {"xai-oauth": {"tokens": {"access_token": "a", "refresh_token": "r"}}}}))
    facts = Facts.read(home, {})
    assert facts.xai_credentials and not Facts.read(tmp_path, {}).xai_credentials
    assert "x_search" in platform_toolsets(TABLE, {}, "cli", facts)
    assert "x_search" not in platform_toolsets(TABLE, {"platform_toolsets": {"cli": ["web"]}}, "cli", facts)


def test_enable_disable_and_list_through_config_yaml(tmp_path: Path) -> None:
    home = _home(tmp_path, {"agent": {"disabled_toolsets": ["search", "memory"]},
                            "mcp_servers": {"gh": {"command": "gh"}}})
    store = ConfigStore(home)
    out = change(store, TABLE, "cli", ["tts", "nope", "discord", "gh:create_issue"], enable=False)
    assert out.splitlines() == ["✗ Unknown toolset 'nope'",
                                "✗ Toolset 'discord' is not available on platform 'cli' (only: discord)",
                                "✓ Disabled: tts, gh:create_issue"]
    saved = store.load(lookup={}.get)
    assert "tts" not in saved.get("platform_toolsets.cli") and "web" in saved.get("platform_toolsets.cli")
    assert saved.get(("mcp_servers", "gh", "tools", "exclude")) == ["create_issue"]
    assert saved.get("known_builtin_toolsets.cli") == sorted(TABLE.configurable_keys)
    change(store, TABLE, "cli", ["memory", "web"], enable=True)  # enabling clears what covers them
    assert store.load(lookup={}.get).get("agent.disabled_toolsets") == []
    text = list_text(TABLE, store.load(lookup={}.get).data, "cli")
    assert "  ✗ disabled  tts  🔊 Text-to-Speech" in text and "  ✓ enabled  memory  💾 Memory" in text
    assert text.endswith("MCP servers:\n  gh  [excluded: create_issue]\n")


def test_summary_lists_each_configured_platform(tmp_path: Path) -> None:
    text = summary_text(TABLE, {"platform_toolsets": {"telegram": ["web"]}}, {"TELEGRAM_BOT_TOKEN": "t"}.get)
    assert "  🖥️  CLI  (17/26)" in text and "  📱 Telegram  (1/26)\n    ✓ 🔍 Web Search & Scraping\n" in text
