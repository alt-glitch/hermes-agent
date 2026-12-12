"""Single-query machine output stays parseable through startup failures and bad tool arguments."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.agent import ToolFinished, ToolStarted
from hermes.cli.repl.stream_json import Stream
from hermes.model import ToolCall
from hermes.tools import Status


def _chat(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(home.parent), "HERMES_HOME": str(home), "PATH": os.environ["PATH"]}
    return subprocess.run([Path(sys.executable).with_name("hermes"), "chat", "--format", "stream-json", *args],
                          env=env, input="", text=True, capture_output=True, timeout=60)


@pytest.mark.parametrize(("args", "reason"), [
    ([], "requires -q/--query."), (["--tui", "-q", "query"], "cannot be used with --tui."),
])
def test_invalid_format_combinations_are_usage_errors(tmp_path: Path, args: list[str], reason: str) -> None:
    result = _chat(tmp_path / "home", *args)
    assert result.returncode == 2 and not result.stdout
    assert f"Error: --format stream-json {reason}" in result.stderr


@pytest.mark.parametrize(("args", "code", "reason"), [
    (["-q", "hello"], 1, "credentials or agent init failed"),
    (["--safe-mode", "--query-file", "-"], 2, "--query-file - is empty"),
    (["--safe-mode", "--query-file", "does-not-exist.txt"], 2, "cannot read --query-file"),
    (["--safe-mode", "--resume", "absent", "-q", "hello"], 1, "Session not found"),
])
def test_startup_failure_always_closes_the_stream(tmp_path: Path, args: list[str], code: int, reason: str) -> None:
    result = _chat(tmp_path / "home", *args)
    assert result.returncode == code, result.stderr
    init, final = map(json.loads, result.stdout.splitlines())
    assert init["type"] == "system" and init["subtype"] == "init"
    assert final["type"] == "result" and final["exit_code"] == code and reason in final["error"]
    assert final["session_id"] == "" and "session_id:" in result.stderr


def test_invalid_inputs_do_not_break_json_or_expose_secrets() -> None:
    output = io.StringIO()
    stream = Stream(output, "example")
    for text in ('{"password":"do-not-show"}', '{"value":NaN}', '{"value":1e9999}', 'broken'):
        call = ToolCall("a", "read_file", text)
        stream.event(ToolStarted(call))
        stream.event(ToolFinished(call, Status.INVALID, "invalid"))
    stream.finish(1)
    assert "do-not-show" not in output.getvalue()
    assert len([json.loads(line) for line in output.getvalue().splitlines()]) == 10
