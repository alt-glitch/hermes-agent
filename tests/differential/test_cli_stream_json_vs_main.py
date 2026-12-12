"""Compare the public JSONL stream with main for interleaved calls, whitespace and token accounting."""

import io
import json
import os
import subprocess
from pathlib import Path

import pytest
from main_tree import launcher, requires_main

from hermes.agent import (
    EndReason,
    ReasoningDelta,
    TextDelta,
    ToolFinished,
    ToolStarted,
    TurnEnded,
    TurnResult,
    UsageReported,
)
from hermes.cli.repl.stream_json import Stream
from hermes.model import ToolCall, Usage
from hermes.tools import Status

MAIN = """
from hermes_cli.stream_json import StreamJsonEmitter
out = StreamJsonEmitter(model='example')
out.bind_session("test")
out.on_text_delta("hello")
out.on_text_delta("\\n  ")
out.on_text_delta("world")
for ident in ("a", "b"):
    out.on_tool_progress("tool.started", "read_file", args={"path": ident}, tool_call_id=ident)
out.on_tool_progress("tool.completed", "read_file", result="missing", is_error=True, tool_call_id="b")
out.on_tool_progress("tool.completed", "read_file", result="x" * 6000, tool_call_id="a")
out.emit_result({"final_response": "hello\\n  world", "input_tokens": 16, "output_tokens": 4,
                 "total_tokens": 20, "cache_read_tokens": 2})
"""


def _records(text: str) -> list[dict[str, object]]:
    result = []
    for line in text.splitlines():
        record = json.loads(line)
        assert record.pop("timestamp") > 0
        if record["type"] in {"result", "tool_result"}:
            assert record.pop("duration_ms") >= 0
        result.append(record)
    return result


@requires_main
def test_stream_as_main(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    expected = subprocess.run([str(launcher()), "python", "-c", MAIN], capture_output=True, text=True,
                              env={**os.environ, "BENCH_HOME": str(tmp_path), "BENCH_CWD": str(tmp_path)},
                              timeout=60, check=True)
    output = io.StringIO()
    stream = Stream(output, "example")
    stream.session = "test"
    stream.event(ReasoningDelta("private"))
    for text in ("hello", "\n  ", "", "world"):
        stream.event(TextDelta(text))
    a, b = (ToolCall(i, "read_file", json.dumps({"path": i})) for i in ("a", "b"))
    stream.event(ToolStarted(a))
    stream.event(ToolStarted(b))
    stream.event(ToolFinished(b, Status.ERROR, "missing"))
    stream.event(ToolFinished(a, Status.OK, "x" * 6000))
    for _ in range(2):
        stream.event(UsageReported(Usage(prompt_tokens=8, completion_tokens=2, total_tokens=10, cache_read_tokens=1)))
    stream.event(TurnEnded(TurnResult(EndReason.ANSWER, text="hello\n  world")))
    assert stream.finish(0) == 0
    assert _records(output.getvalue()) == _records(expected.stdout)
    assert capsys.readouterr().err == expected.stderr
