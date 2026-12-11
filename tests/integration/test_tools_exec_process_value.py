"""The background process on the local backend, through the real tools (`terminal`, `process_manage`), seen as the
model sees it (tool JSON, completion notices) and as a surface sees it (`Processes.value`, `process_values`).

Each test cites the `main` fix whose behaviour it holds (`plans/product.md`, "Five fixes replayed").
"""

import json
import os
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from hermes.core.background import Exited, NotSent, Sent, Signalled, proc_id
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.tools.exec import completions, follow_process, process_values, send_to_process
from hermes.tools.exec.environment import existing_processes
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("posix")
SECRET = "sk-proj-" + "Q7f2" * 10  # a key the redactor knows by its shape


def _ctx(tmp: Path, session: str = "conv-a") -> ToolContext:
    (tmp / "home").mkdir(exist_ok=True)
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp), "TMPDIR": str(tmp)}
    home = Home.at(tmp / "home")
    return ToolContext(home=home, cwd=tmp, environ=environ, session_id=session, platform="cli",
                       config=ConfigStore(Path(os.fspath(home))).load(lookup=environ.get), state=ConversationState())


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[ToolContext]:
    context = _ctx(tmp_path)
    yield context
    context.state.close()


def _start(ctx: ToolContext, command: str, **extra: Any) -> str:
    return json.loads(terminal({"command": command, "background": True, **extra}, ctx))["session_id"]


def _manage(ctx: ToolContext, **args: Any) -> dict[str, Any]:
    return json.loads(process_manage(args, ctx))


def test_a_wait_that_saw_the_end_consumes_the_completion_notice(ctx: ToolContext) -> None:
    """`main` 03e6f4f00d: wait, read_log and kill mark the process consumed, so the model is not told twice."""
    sid = _start(ctx, "exit 4", notify_on_complete=True)
    assert _manage(ctx, action="wait", session_id=sid, timeout=10)["exit_code"] == 4
    assert [n for n in completions(ctx.state) if n.kind == "completion"] == []


def test_an_acknowledged_poll_consumes_the_completion_it_reported(ctx: ToolContext) -> None:
    """`main` f6945b7662: `poll(acknowledge=true)` that reports the exit consumes it; a plain poll does not."""
    acked, plain = _start(ctx, "exit 0", notify_on_complete=True), _start(ctx, "exit 0", notify_on_complete=True)
    procs = existing_processes(ctx.state)
    assert procs is not None
    for ident in (acked, plain):
        proc = procs.find(ident)
        assert proc is not None and proc.completion.wait(10) is not None  # the monitor saw the end
    assert _manage(ctx, action="poll", session_id=plain)["status"] == "exited"
    _manage(ctx, action="poll", session_id=acked, acknowledge=True)
    told = {n.session_id for n in completions(ctx.state) if n.kind == "completion"}
    assert acked not in told and plain in told


def test_another_conversations_result_is_not_found(tmp_path: Path) -> None:
    """`main` 594563acef: a process belongs to its conversation, checked by key: another conversation on the same
    profile cannot read or kill it, even from its saved result."""
    mine, theirs = _ctx(tmp_path, "conv-a"), _ctx(tmp_path, "conv-b")
    try:
        sid = _start(mine, "echo private")
        _manage(mine, action="wait", session_id=sid, timeout=10)
        assert _manage(theirs, action="poll", session_id=sid)["status"] == "not_found"
        assert _manage(theirs, action="kill", session_id=sid)["status"] == "not_found"
        assert _manage(mine, action="poll", session_id=sid)["status"] == "exited"
    finally:
        mine.state.close()
        theirs.state.close()


def test_a_kill_racing_the_end_leaves_one_end_everywhere(ctx: ToolContext) -> None:
    """`main` 0724a6a0fd: a kill landing while the reader finalises the exit keeps one outcome; the value, the
    tool's answer and the receipt agree."""
    sid = _start(ctx, "sleep 0.05")
    killed = _manage(ctx, action="kill", session_id=sid)
    [value] = process_values(ctx.state)
    receipt = json.loads((Path(os.fspath(ctx.home)) / "logs" / "process-results" / f"{sid}.json").read_text())
    assert isinstance(value.state, Exited | Signalled)
    expected = ("killed", -15) if isinstance(value.state, Signalled) else ("exited", 0)
    assert (receipt["completion_reason"], receipt["exit_code"]) == expected
    assert killed.get("completion_reason", "exited") == expected[0]


def test_the_values_tail_is_redacted_before_it_is_cut(ctx: ToolContext) -> None:
    """`main` 6d12650ab6 (mask background-output cuts): the tail a surface shows is cut from redacted text, so a
    key straddling the cut never shows a fragment the redactor no longer recognises."""
    pad = 2000 - 12  # the 2,000-character tail starts 12 characters before the key ends
    sid = _start(ctx, f"printf '%s' '{SECRET}'; head -c {pad} /dev/zero | tr '\\0' x")
    _manage(ctx, action="wait", session_id=sid, timeout=10)
    [value] = process_values(ctx.state)
    assert value.output.seen == len(SECRET) + pad and SECRET[-12:] not in value.output.tail


def _printed(ctx: ToolContext) -> threading.Event:
    """Set each time a background process prints more (the host's `observe_output`)."""
    arrived = threading.Event()
    ctx.state.observe_output = lambda _process: arrived.set()
    return arrived


def _settled(ctx: ToolContext, sid: str) -> None:
    procs = existing_processes(ctx.state)
    proc = procs.find(sid) if procs is not None else None
    assert proc is not None and proc.completion.wait(seconds(10)) is not None


def test_a_follower_reads_what_a_running_process_prints_by_offset_and_types_into_it(ctx: ToolContext) -> None:
    """The live stream and stdin a surface needs (`plans/product.md` §5 `process.follow`, `processes.send`): what was
    printed after the follower's offset, nothing twice, the rest after the person's line reached the process."""
    arrived = _printed(ctx)
    sid = proc_id(_start(ctx, "printf 'one\\n'; read line; printf 'got:%s\\n' \"$line\"", pty=True))
    first = follow_process(ctx.state, sid, 0)
    while first is not None and "one" not in first.text:
        assert arrived.wait(10), first
        arrived.clear()
        first = follow_process(ctx.state, sid, 0)
    assert first is not None and not first.done and not first.gap and first.offset == 0
    assert send_to_process(ctx.state, sid, "hello\n") == Sent(process=sid, written=6)
    _settled(ctx, sid)
    rest = follow_process(ctx.state, sid, first.next)
    assert rest is not None and rest.done and rest.offset == first.next and "got:hello" in rest.text
    assert "one" not in rest.text
    again = follow_process(ctx.state, sid, rest.next)
    assert again is not None and (again.text, again.offset, again.done) == ("", rest.next, True)
    assert send_to_process(ctx.state, sid, "late\n") == NotSent(process=sid, reason="finished")
    assert follow_process(ctx.state, proc_id("proc_000000000000"), 0) is None


def test_stdin_is_refused_by_reason_and_dropped_output_is_a_gap(ctx: ToolContext) -> None:
    """A background command without a pty has no stdin (the person is told why, as the model is); output older than
    what the registry keeps is reported as a gap from the offset where the kept text starts, never invented."""
    quiet = proc_id(_start(ctx, "sleep 30"))
    assert send_to_process(ctx.state, quiet, "x\n") == NotSent(process=quiet, reason="no_stdin")
    loud = proc_id(_start(ctx, "head -c 300000 /dev/zero | tr '\\0' 'y'"))
    _settled(ctx, loud)
    chunk = follow_process(ctx.state, loud, 0)
    assert chunk is not None and chunk.gap and chunk.next == 300_000 and chunk.offset == 300_000 - len(chunk.text)
    assert chunk.done and set(chunk.text) == {"y"}
