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
    single = launch.parse(_context(tmp_path, "-q", "hi", "--oneshot", *flags))
    assert single.options.session().max_turns == value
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


def test_title_reservation_survives_failure_before_first_turn(tmp_path: Path) -> None:
    first = _context(tmp_path, "--tui", "-c", "Study", "--create-if-missing")
    ok, sid = tui._session(first)
    assert ok and sid
    assert tui._session(first) == (True, sid)
    retry = launch.parse(_context(tmp_path, "-c", "Study", "-q", "one"))
    found = launch.resolve(tmp_path, retry, tmp_path)
    assert found == launch.Resolved(launch.Target.FOUND, sid, "Study", reserved=True)


def test_bare_continue_warns_but_still_attempts_to_continue(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from hermes.cli.commands import chat

    ctx = _context(tmp_path, "--safe-mode", "-c", "--create-if-missing", "-q", "one")
    assert chat.main(ctx) == 1
    err = capsys.readouterr().err
    assert "--create-if-missing requires a session name" in err and "No previous CLI session" in err
    assert not (tmp_path / "state.db").exists()


def test_leading_image_and_explicit_flag_preserve_order_and_collapse_duplicates(tmp_path: Path) -> None:
    png, jpg = tmp_path / "file name.PNG", tmp_path / "also.jpg"
    png.touch()
    jpg.touch()
    for token in (str(png), f'"{png}"', png.as_uri(), "~/file\\ name.PNG"):
        pair = launch.parse(_context(tmp_path, "-q", f"{token} describe both", "--image", "$HOME/also.jpg"))
        assert pair.query == "describe both" and pair.images == (png, jpg)
    repeated = launch.parse(_context(tmp_path, "-q", str(png), "--image", png.as_uri()))
    assert repeated.query == "[User attached image: file name.PNG]" and repeated.images == (png,)
    only = launch.parse(_context(tmp_path, "--image", png.as_uri()))
    assert only.query == "[image attached]" and only.images == (png,)


def test_missing_drop_is_text_but_explicit_bad_attachment_fails(tmp_path: Path) -> None:
    prose = "/goal see if /missing.png exists"
    assert launch.parse(_context(tmp_path, "-q", prose)).query == prose
    with pytest.raises(launch.QueryError, match="Image file not found"):
        launch.parse(_context(tmp_path, "-q", "one", "--image", "https://example.invalid/missing.png"))
    text = tmp_path / "words.txt"
    text.touch()
    with pytest.raises(launch.QueryError, match="Not a supported image file"):
        launch.parse(_context(tmp_path, "-q", "one", "--image", str(text)))
