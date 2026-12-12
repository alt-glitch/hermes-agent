"""Slack manifest generation and the matching menu seen by messaging adapters."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.core.i18n import Strings
from hermes.gateway.adapter import Command
from hermes.gateway.platforms.telegram.menu import Menu
from hermes.gateway.process.runtime import command_menu


def _run(home: Path, *args: str, code: int = 0) -> str:
    result = subprocess.run(
        [sys.executable, "-I", "-m", "hermes.cli", "slack", "manifest", *args],
        text=True, capture_output=True, timeout=10, cwd=home,
        env={**os.environ, "HOME": str(home), "HERMES_HOME": str(home), "HERMES_LANGUAGE": "en"},
    )
    assert result.returncode == code, (result.stdout, result.stderr)
    if code:
        assert not result.stdout
        return result.stderr
    return result.stdout


def test_manifest_and_menu_agree_on_commands(tmp_path: Path) -> None:
    document = json.loads(_run(tmp_path))
    features = document["features"]
    assert "assistant_view" in features and "agent_view" not in features
    assert "assistant:write" in document["oauth_config"]["scopes"]["bot"]
    assert document["settings"]["socket_mode_enabled"]
    assert "assistant_thread_started" in document["settings"]["event_subscriptions"]["bot_events"]
    rows = features["slash_commands"]
    assert rows == json.loads(_run(tmp_path, "--slashes-only"))
    assert rows[0]["command"] == "/hermes"
    names = {row["command"] for row in rows}
    assert len(names) == len(rows) == 50
    assert {"/blueprint", "/suggestions", "/model", "/help", "/steer", "/queue"} <= names
    assert not names.intersection({"/status", "/topic", "/billing", "/verbose"})
    assert all(row["url"].endswith("/slack/commands") and not row["should_escape"] for row in rows)
    slack = {row.name for row in command_menu("slack", {}, Strings())}
    assert names - {"/hermes"} <= {f"/{name}" for name in slack}
    assert {"ctx", "compact", "q", "s", "bp", "suggest", "status", "billing", "topup"} <= slack
    assert "verbose" not in slack


def test_profile_specific_command_visibility_and_labels(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("display:\n  tool_progress_command: true\nskills:\n  write_approval: true\n")
    (tmp_path / "locales").mkdir()
    (tmp_path / "locales" / "en.yaml").write_text("slash:\n  skills:\n    description: Profile skills\n")
    rows = json.loads(_run(tmp_path, "--slashes-only"))
    labels = {row["command"]: row["description"] for row in rows}
    assert "/verbose" in labels and labels["/skills"] == "Profile skills"


def test_write_manifest_and_preserve_utf8_description(tmp_path: Path) -> None:
    text = "🐈" * 173 + "\r\n"
    source = tmp_path / "about.txt"
    source.write_bytes(text.encode("utf-8-sig"))
    assert not _run(tmp_path, "--agent-view", "--long-description-file", str(source), "--name", "Helper", "--write")
    target = tmp_path / "slack-manifest.json"
    document = json.loads(target.read_text())
    assert document["display_information"]["long_description"] == text
    assert document["features"]["bot_user"]["display_name"] == "Helper"
    assert "agent_view" in document["features"] and "assistant_view" not in document["features"]
    assert "assistant:write" in document["oauth_config"]["scopes"]["bot"]
    events = document["settings"]["event_subscriptions"]["bot_events"]
    assert {"app_context_changed", "app_home_opened", "message.im"} <= set(events)
    assert "assistant_thread_started" not in events
    other = tmp_path / "out" / "plain.json"
    assert not _run(tmp_path, "--no-assistant", "--write", str(other))
    plain = json.loads(other.read_text())
    assert not {"agent_view", "assistant_view"}.intersection(plain["features"])
    assert "assistant:write" not in plain["oauth_config"]["scopes"]["bot"]
    assert json.loads(target.read_text()) == document


@pytest.mark.parametrize(("args", "message"), [
    (["--long-description", "x" * 174], "at least 175"),
    (["--long-description", "x" * 4001], "at most 4000"),
    (["--long-description-file", "absent"], "cannot read"),
    (["--long-description-file", "absent", "--slashes-only"], "cannot be used"),
    (["--agent-view", "--no-assistant"], "not allowed"),
])
def test_invalid_manifest_does_not_overwrite_existing_file(tmp_path: Path, args: list[str], message: str) -> None:
    target = tmp_path / "slack-manifest.json"
    target.write_text("existing")
    assert message in _run(tmp_path, *args, "--write", code=2)
    assert target.read_text() == "existing"


def test_telegram_menu_ranks_before_limit_and_registers_only_canonical_names() -> None:
    commands = command_menu("telegram", {}, Strings())
    rows = Menu().entries(commands)
    assert len(rows) == 60
    assert [row["command"] for row in rows[:3]] == ["help", "new", "stop"]
    assert not {row["command"] for row in rows}.intersection({"reset", "topup", "q"})
    priority = {"priority": ["my-command", "my-command", "blueprint"], "max_commands": 3}
    decorated = (*commands, Command("my-command", "Prompt — text"))
    rows = Menu.parse(priority).entries(decorated)
    assert [row["command"] for row in rows] == ["my_command", "blueprint", "help"]
    assert rows[0]["description"] == "Prompt - text"
    assert Menu.parse({**priority, "priority_mode": "append"}).entries(decorated) == Menu(3).entries(commands)
    replaced = Menu.parse({**priority, "priority_mode": "replace"}).entries(decorated)
    assert [row["command"] for row in replaced] == ["my_command", "blueprint", "start"]
    assert Menu.parse({"max_commands": -8}).limit == 1
    assert Menu.parse({"max_commands": "bad"}).limit == 60
    assert Menu.parse({"max_commands": 600}).limit == 100
