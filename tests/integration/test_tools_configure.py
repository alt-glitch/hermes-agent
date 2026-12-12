"""Interactive tool settings from the real terminal and the same setup flow driven step by step."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.secret import Secret
from hermes.services.setup import start
from hermes.services.setup.flow import Wizard
from hermes.services.setup.steps import (
    Cancel,
    Checked,
    Checklist,
    Choice,
    Confirmed,
    Done,
    Keyed,
    Masked,
    Picked,
    Step,
    Typed,
)
from hermes.services.setup.wizard import Request

HERMES = str(Path(sys.executable).with_name("hermes"))


def _environment(home: Path) -> dict[str, str]:
    return {"PATH": os.environ["PATH"], "HERMES_HOME": str(home), "HOME": str(home), "TERM": "xterm-256color",
            "TERMINAL_CWD": str(home), "LANG": "C.UTF-8"}


def _select(wizard: Wizard, label: str) -> None:
    step = wizard.now
    assert isinstance(step, Step) and isinstance(step.ask, Choice)
    matches = [i for i, title in enumerate(step.ask.options) if label in title]
    assert len(matches) == 1, step.ask.options
    wizard.answer(Picked(matches[0]))


@pytest.mark.parametrize("args", [[], ["--summary"]])
def test_piped_input_does_not_configure_tools(tmp_path: Path, args: list[str]) -> None:
    done = subprocess.run([HERMES, "tools", *args], env=_environment(tmp_path), cwd=tmp_path, input="1\n",
                          text=True, capture_output=True, timeout=10, check=False)
    assert done.returncode == 1 and "requires an interactive terminal" in done.stderr
    assert not (tmp_path / "config.yaml").exists()


@pytest.mark.skipif(os.name != "posix", reason="The PTY driver uses termios.")
def test_summary_follows_profile_tokens_without_writing(tmp_path: Path) -> None:
    from tests.e2e.repl_pty import Terminal

    store = ConfigStore(tmp_path)
    store.set_secret("TELEGRAM_BOT_TOKEN", "fixture-telegram")
    with Terminal.spawn([HERMES, "tools", "--summary"], env=_environment(tmp_path), cwd=tmp_path) as term:
        assert term.wait_exit(10) == 0
        screen = term.transcript()
    assert "Tool Summary" in screen and "CLI" in screen and "Telegram" in screen
    assert "fixture-telegram" not in screen and "Slack" not in screen
    assert not (tmp_path / "config.yaml").exists()


@pytest.mark.skipif(os.name != "posix", reason="The PTY driver uses termios.")
def test_checklist_applies_only_visible_changes_and_preserves_concurrent_edits(tmp_path: Path) -> None:
    from tests.e2e.repl_pty import Terminal

    store = ConfigStore(tmp_path)
    store.set_secret("TELEGRAM_BOT_TOKEN", "fixture-telegram")
    store.set(("platform_toolsets", "cli"), ["file"])
    path = ("platform_toolsets", "telegram")
    store.set(path, ["web", "custom"])
    store.set(("mcp_servers", "local", "command"), "unused")
    with Terminal.spawn([HERMES, "tools"], env=_environment(tmp_path), cwd=tmp_path) as term:
        term.wait_text("Configure MCP server tools", timeout=8)
        term.type("j\r")
        term.wait_text("Web Search", timeout=6)
        assert "Speech-to-Text" not in term.transcript()
        store.set(path, ["web", "custom", "memory", "local"])
        term.type(" ")
        term.wait_text("[ ] 🔍", timeout=5)
        term.press("enter")
        term.wait_text("Configure all platforms", screen_only=True, timeout=6)
        term.type("k\r")
        assert term.wait_exit(10) == 0
    saved = store.user()
    assert saved["platform_toolsets"] == {"cli": ["file"], "telegram": ["custom", "local", "memory"]}
    assert saved["known_builtin_toolsets"]["telegram"]
    assert saved["mcp_servers"] == {"local": {"command": "unused"}}


@pytest.mark.skipif(os.name != "posix", reason="The PTY driver uses termios.")
def test_reconfigure_key_in_terminal_is_masked_and_saved_only_in_profile_env(tmp_path: Path) -> None:
    from tests.e2e.repl_pty import Terminal

    with Terminal.spawn([HERMES, "tools"], env=_environment(tmp_path), cwd=tmp_path) as term:
        term.wait_text("Reconfigure an existing", timeout=8)
        term.type("j\r")
        term.wait_text("Which tool", timeout=6)
        term.type("/browser\r")
        term.wait_text("Select Browser", timeout=6)
        term.type("/browser use\r")
        term.wait_text("BROWSER_USE_API_KEY", timeout=6)
        term.type("local-only-credential\r")
        term.wait_text("Reconfigure an existing", screen_only=True, timeout=6)
        term.type("k\r")
        assert term.wait_exit(10) == 0
        assert "local-only-credential" not in term.transcript()
    store = ConfigStore(tmp_path)
    assert store.env().raw["BROWSER_USE_API_KEY"] == "local-only-credential"
    assert store.user()["browser"]["cloud_provider"] == "browser-use"
    assert "local-only-credential" not in store.config_path.read_text()


def test_global_checklist_and_metrics_are_profile_scoped(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    store.set_secret("DISCORD_BOT_TOKEN", "fixture-discord")
    store.set(("platform_toolsets",), {"cli": ["skills"], "discord": ["discord", "custom"]})
    wizard = start(tmp_path, {}, Request.SECTION_TOOLS)
    _select(wizard, "all platforms")
    step = wizard.now
    assert isinstance(step, Step) and isinstance(step.ask, Checklist)
    memory = next(i for i, title in enumerate(step.ask.items) if "Memory" in title)
    wizard.answer(Checked(step.ask.selected | {memory}))
    saved = store.user()["platform_toolsets"]
    assert saved["cli"] == ["memory", "skills"]
    assert saved["discord"] == ["custom", "discord", "memory", "skills"]
    _select(wizard, "metrics")
    wizard.answer(Confirmed(False))
    _select(wizard, "Done")
    assert isinstance(wizard.now, Done)
    assert store.user()["telemetry"]["shared_metrics"] == {"enabled": False, "send": False, "offer_version": 2}


def test_cancel_before_extract_discards_search_key_and_route(tmp_path: Path) -> None:
    wizard = start(tmp_path, {}, Request.SECTION_TOOLS)
    _select(wizard, "Reconfigure")
    _select(wizard, "Web Search")
    _select(wizard, "Tavily")
    step = wizard.now
    assert isinstance(step, Step) and isinstance(step.ask, Masked)
    wizard.answer(Keyed(Secret("local-only-key")))
    wizard.answer(Cancel())
    assert not (tmp_path / ".env").exists() and not (tmp_path / "config.yaml").exists()


def test_web_providers_have_separate_routes_and_credentials(tmp_path: Path) -> None:
    wizard = start(tmp_path, {}, Request.SECTION_TOOLS)
    _select(wizard, "Reconfigure")
    _select(wizard, "Web Search")
    _select(wizard, "Tavily")
    wizard.answer(Keyed(Secret("local-only-key")))
    _select(wizard, "Exa (free")
    _select(wizard, "Done")
    store = ConfigStore(tmp_path)
    web = store.user()["web"]
    assert web["search_backend"] == "tavily" and web["extract_backend"] == "exa"
    assert web["provider_tier"]["exa"] == "free"
    assert store.env().raw["TAVILY_API_KEY"] == "local-only-key"
    assert "local-only-key" not in store.config_path.read_text()


def test_vision_custom_and_auto_leave_the_conversation_provider_intact(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    primary = {"provider": "custom", "base_url": "https://main.example/v1", "default": "chat"}
    store.set(("model",), primary)
    store.set(("auxiliary", "vision"), {"provider": "other", "api_key_env": "OLD_KEY", "extra_headers": {"X": "a"}})
    wizard = start(tmp_path, {}, Request.SECTION_TOOLS)
    _select(wizard, "Reconfigure")
    _select(wizard, "Vision")
    _select(wizard, "Custom")
    wizard.answer(Typed("https://vision.example/v1"))
    wizard.answer(Keyed(Secret("local-vision-key")))
    wizard.answer(Typed("vision"))
    expected = {"provider": "custom", "model": "vision", "base_url": "https://vision.example/v1"}
    assert store.user()["auxiliary"]["vision"] == {**expected, "api_key": "${AUXILIARY_VISION_API_KEY}"}
    assert store.load(lookup=store.env().raw.get).data["auxiliary"]["vision"]["api_key"] == "local-vision-key"
    assert "local-vision-key" not in store.config_path.read_text()
    _select(wizard, "Reconfigure")
    _select(wizard, "Vision")
    _select(wizard, "Auto")
    _select(wizard, "Done")
    assert not store.user().get("auxiliary", {}).get("vision") and store.user()["model"] == primary
