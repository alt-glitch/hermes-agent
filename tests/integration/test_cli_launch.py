"""The CLI and both terminal interfaces use the session settings from the same parsed argv."""

import os
import sys
from pathlib import Path

import pytest

from hermes.cli import parser
from hermes.cli.argv import scan
from hermes.cli.commands import tui
from hermes.cli.context import Context
from hermes.cli.repl import launch
from hermes.core.home import Home


def _context(tmp_path: Path, *args: str) -> Context:
    invocation = scan(["chat", *args])
    parsed, _ = parser.parse(list(invocation.rest), lambda: {"home": str(tmp_path), "home_path": str(tmp_path)})
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "HERMES_TUI_YOLO": "1", "HERMES_TUI_MAX_TURNS": "9"}
    return Context(invocation, Home.at(tmp_path), env, parsed)


@pytest.mark.parametrize("value", [None, -1, 0, 3])
def test_limit_overrides_include_zero_and_only_this_launch(tmp_path: Path, value: int | None) -> None:
    flags = [] if value is None else ["--max-turns", str(value)]
    classic = launch.parse(_context(tmp_path, "--cli", *flags))
    assert classic.options.session().max_turns == value
    env = tui._environment(_context(tmp_path, "--tui", *flags), None)
    assert env.get("HERMES_TUI_MAX_TURNS") == (None if value is None else str(value))
    assert "HERMES_TUI_YOLO" not in env


def test_tool_and_approval_policy_is_forwarded_only_to_the_ui(tmp_path: Path) -> None:
    ctx = _context(tmp_path, "--tui", "-t", "web, file", "-s", "one", "-s", "two,three", "--checkpoints",
                   "--pass-session-id", "--ignore-rules", "--accept-hooks", "--yolo")
    env = tui._environment(ctx, None)
    assert env["HERMES_TUI_TOOLSETS"] == "web,file"
    assert env["HERMES_TUI_SKILLS"] == "one,two,three"
    for flag in ("CHECKPOINTS", "PASS_SESSION_ID", "IGNORE_RULES", "ACCEPT_HOOKS", "YOLO"):
        assert env["HERMES_TUI_" + flag] == "1"
    assert "HERMES_YOLO_MODE" not in env and "HERMES_ACCEPT_HOOKS" not in env


def test_oneshot_query_on_a_terminal_never_enters_the_repl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    assert launch.parse(_context(tmp_path, "-q", "hello")).mode == launch.Mode.REPL
    assert launch.parse(_context(tmp_path, "-q", "hello", "--oneshot")).mode == launch.Mode.SINGLE
