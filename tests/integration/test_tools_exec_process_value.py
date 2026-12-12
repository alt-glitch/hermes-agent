"""The background process on the local backend, through the real tools (`terminal`, `process_manage`), seen as the
model sees it (tool JSON, completion notices) and as a surface sees it (`Processes.value`, `process_values`).

Each test cites the `main` fix whose behaviour it holds (`plans/product.md`, "Five fixes replayed").
"""

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from hermes.core.background import Exited, Signalled
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec import completions, process_values
from hermes.tools.exec.environment import existing_processes
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.results import history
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
    read = {ident: procs.value(proc).output.read for ident in (acked, plain) if (proc := procs.find(ident))}
    assert read == {acked: True, plain: False}  # what a chat platform reads before announcing (gateway's ask)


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


def test_live_output_opt_out_cannot_write_secrets_into_process_files(tmp_path: Path) -> None:
    """Like original terminal_backends/process_registry_results.py, always mask on disk."""
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("security:\n  redact_secrets: false\n")
    context = _ctx(tmp_path)
    try:
        assert context.config.get("security.redact_secrets") is False
        sid = _start(context, f"echo {SECRET}; sleep 0.4", watch_patterns=[SECRET])
        running = (home / "processes.json").read_text()
        result = _manage(context, action="wait", session_id=sid, timeout=10)
        assert SECRET in result["output"]
        saved = (home / "logs" / "process-results" / f"{sid}.json").read_text()
        assert SECRET not in saved
        assert SECRET not in running
    finally:
        context.state.close()


def test_a_large_foreground_answer_still_masks_its_saved_copy(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("security:\n  redact_secrets: false\n")
    context = _ctx(tmp_path)
    try:
        (tmp_path / "large").write_text(SECRET + "\n" + "test output\n" * 6000)
        answer = json.loads(terminal({"command": "cat large"}, context))
        assert SECRET in answer["output"]
        assert SECRET not in Path(answer["full_output_path"]).read_text()
    finally:
        context.state.close()


def test_command_results_follow_the_parent_and_old_receipts_still_work(ctx: ToolContext) -> None:
    home = ctx.home.path
    directory = home / "logs" / "process-results"
    directory.mkdir(parents=True)
    ident = "proc_000000000123"
    record = {"id": ident, "command": "exit 7", "cwd": "/tmp", "task_id": "legacy",
              "owner_task_id": "different", "session_key": "different", "parent_session_id": ctx.session_id,
              "started_at": 1234.5, "exit_code": 7, "completion_reason": "exited", "termination_source": "",
              "notify_on_complete": True, "output": "old text"}
    path = directory / f"{ident}.json"
    path.write_text(json.dumps(record))
    # A corrupt or misnamed file, a symlink and a hosted result cannot supply local history.
    (directory / "proc_000000000124.json").write_text(json.dumps(record))
    (directory / "proc_000000000125.json").write_text("{")
    (directory / "proc_000000000126.json").write_text(json.dumps(dict(record, id="proc_000000000126", sandbox_key="t")))
    (directory / "proc_000000000127.json").write_text(json.dumps(dict(record, id="proc_000000000127", exit_code=True)))
    external = home / "other.json"
    external.write_text(json.dumps(dict(record, id="proc_000000000128")))
    (directory / "proc_000000000128.json").symlink_to(external)

    assert history(home, {"different"}, ()) == ()
    [value] = history(home, {ctx.session_id}, ())
    assert value.id == ident and value.started_at == record["started_at"]
    assert isinstance(value.state, Exited) and value.state.code == 7 and value.state.at == path.stat().st_mtime
    assert value.output.tail == record["output"]
    assert _manage(ctx, action="wait", session_id=ident)["exit_code"] == 7
    assert completions(ctx.state) == []


def test_process_history_is_read_only_and_bounded(ctx: ToolContext) -> None:
    home = ctx.home.path
    directory = home / "logs" / "process-results"
    directory.mkdir(parents=True)
    ident = "proc_000000000123"
    path = directory / f"{ident}.json"
    path.write_text(json.dumps({"id": ident, "command": "echo expired", "parent_session_id": ctx.session_id,
                                "started_at": 0, "exit_code": 0, "completion_reason": "exited", "output": "expired"}))
    os.utime(path, (1, 1))
    assert not history(home, {ctx.session_id}, ())
    assert path.is_file()


def test_history_keeps_the_consumed_result_after_close(ctx: ToolContext) -> None:
    sid = _start(ctx, "echo hello; exit 3", notify_on_complete=True)
    assert _manage(ctx, action="wait", session_id=sid, timeout=10)["exit_code"] == 3
    live = process_values(ctx.state)
    assert live[0].output.read
    assert history(ctx.home.path, {ctx.session_id}, live) == live
    ctx.state.close()
    assert history(ctx.home.path, {ctx.session_id}, ()) == live
