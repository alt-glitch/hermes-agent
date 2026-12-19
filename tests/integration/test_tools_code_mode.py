"""Code mode through the real execute_code handler and a real interpreter: a program's calls take the same approval
path a direct call takes (an `approvals.deny` rule and the hardline floor refuse a nested command, which the program
catches as `ToolError`), the call budget refuses at the call site, any tool of the conversation is reachable by name,
and the run is published as values whose calls each end once."""

import itertools
import json
import os
import select
import threading
from pathlib import Path

import pytest

from hermes.agent.questions import Asking, OpenQuestion
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.program import Program, ProgramCallFailed
from hermes.model import Cancel, ToolCall
from hermes.tools.exec.code.handler import execute_code
from hermes.tools.exec.code.program import ProgramRun
from hermes.tools.questions.types import ApprovalReply
from hermes.tools.questions.waits import HumanWaits
from hermes.tools.registry.dispatch import run
from hermes.tools.registry.surface import build
from hermes.tools.registry.types import ConversationState, SurfaceContext, ToolContext, ToolOutcome

pytestmark = pytest.mark.platforms("linux")


class _Hooks:
    """A plugin's `tool.before` / `tool.after`: records who each call is for."""

    def __init__(self) -> None:
        self.before_calls: list[tuple[str, str, str]] = []
        self.after_calls: list[tuple[str, str]] = []

    def before(self, session_id: str, call_id: str, name: str, args: object) -> tuple[None, str]:
        self.before_calls.append((session_id, call_id, name))
        return None, ""

    def start(self, event: object) -> None:
        pass   # only tool.before / tool.after are watched here

    def after(self, session_id: str, call_id: str, name: str, args: object, result: str, status: str,
              duration_ms: int) -> None:
        self.after_calls.append((session_id, name))


def _dispatch(tmp_path: Path, code: str, *, disabled: tuple[str, ...] = (),
              hooks: _Hooks | None = None, code_mode: bool = True) -> dict:
    """execute_code as the agent loop runs it: through `registry.dispatch.run` on the conversation's surface."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    (home / "config.yaml").write_text(f"code_execution:\n  code_mode: {str(code_mode).lower()}\n"
                                      "approvals:\n  mode: off\n")
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    config = ConfigStore(home).load(lookup=environ.get)
    surface = build(SurfaceContext("cli", "fake-model", "custom", False, config, environ, disabled_toolsets=disabled))
    state = ConversationState()
    ctx = ToolContext(home=Home.at(home), cwd=work, environ=environ, config=config, session_id="s1", platform="cli",
                      state=state, hooks=hooks)
    try:
        ran = run(ToolCall("call_1", "execute_code", json.dumps({"code": code})), surface, ctx)
        return json.loads(ran.outcome.content)
    finally:
        state.close()


def _run(tmp_path: Path, code: str, config: str = "",
         files: dict[str, str] | None = None) -> tuple[dict, list[Program]]:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    for name, text in (files or {}).items():
        (work / name).write_text(text)
    (home / "config.yaml").write_text("code_execution:\n  code_mode: true\n" + config)
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    seen: list[Program] = []
    state = ConversationState(observe_program=seen.append)
    ctx = ToolContext(home=Home.at(home), cwd=work, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                      session_id="s1", platform="cli", state=state, call_id="call_1")
    try:
        outcome = execute_code({"code": code}, ctx)
    finally:
        state.close()
    # Code mode answers with the program beside the text: what its row stores is the last value surfaces saw (D10).
    assert isinstance(outcome, ToolOutcome) and outcome.program == seen[-1] and outcome.program.settled
    return json.loads(outcome.content), seen


def test_a_deny_rule_refuses_a_nested_command_and_the_program_catches_it(tmp_path: Path) -> None:
    code = ("from hermes_tools import terminal, ToolError\n"
            "try:\n    terminal('curl https://example.invalid/x')\nexcept ToolError as e:\n"
            "    print('refused', e.status, e.tool, e.arguments['command'])\n"
            "print(terminal('echo still-here')['output'].strip())\n")
    result, seen = _run(tmp_path, code, "approvals:\n  deny:\n    - 'curl *'\n")
    assert result["status"] == "success", result
    assert "refused denied terminal curl https://example.invalid/x" in result["output"]
    assert "still-here" in result["output"]
    calls = seen[-1].calls
    assert [(c.tool, c.state.kind) for c in calls] == [("terminal", "failed"), ("terminal", "succeeded")]
    assert isinstance(calls[0].state, ProgramCallFailed) and calls[0].state.status == "denied"


def test_the_hardline_floor_holds_inside_a_program_even_with_approvals_off(tmp_path: Path) -> None:
    code = ("from hermes_tools import terminal, ToolError\n"
            "try:\n    terminal('rm -rf /')\nexcept ToolError as e:\n    print('blocked', e.status)\n")
    result, seen = _run(tmp_path, code, "approvals:\n  mode: off\n")
    assert "blocked denied" in result["output"], result
    assert seen[-1].calls[0].state.kind == "failed"


def test_the_call_past_the_budget_raises_at_its_call_site_and_is_recorded_refused(tmp_path: Path) -> None:
    code = ("from hermes_tools import terminal, ToolError\n"
            "for i in range(3):\n    try:\n        terminal(f'echo {i}')\n"
            "    except ToolError as e:\n        print('call', i, e.status)\n")
    result, seen = _run(tmp_path, code, "  max_tool_calls: 2\napprovals:\n  mode: off\n")
    assert "call 2 budget" in result["output"] and result["tool_calls_made"] == 2, result
    assert [c.state.kind for c in seen[-1].calls] == ["succeeded", "succeeded", "refused"]
    assert seen[-1].state.kind == "succeeded"


def test_any_tool_is_reachable_by_name_and_an_unknown_one_fails_typed(tmp_path: Path) -> None:
    code = ("from hermes_tools import call_tool, ToolError\n"
            "print(call_tool('search_files', pattern='needle', target='content', path='.')['total_count'])\n"
            "try:\n    call_tool('no_such_tool')\nexcept ToolError as e:\n    print('unknown', e.status)\n")
    result, _seen = _run(tmp_path, code, files={"hay.txt": "a needle here\n"})
    assert result["output"].splitlines() == ["1", "unknown unknown_tool"], result


def test_off_keeps_mains_seven_functions_and_dict_errors(tmp_path: Path) -> None:
    code = ("import hermes_tools\nprint(sorted(n for n in dir(hermes_tools) if n in ('call_tool', 'ToolError', "
            "'read_file', 'memory')))\nprint(hermes_tools.read_file('missing.txt').get('error') is not None)\n")
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    state = ConversationState()
    ctx = ToolContext(home=Home.at(home), cwd=work, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                      session_id="s1", platform="cli", state=state)
    try:
        result = json.loads(execute_code({"code": code}, ctx))
    finally:
        state.close()
    assert result["output"].splitlines() == ["['read_file']", "True"], result


def test_a_program_cannot_reach_a_nested_program_a_question_or_a_child_agent(tmp_path: Path) -> None:
    code = ("from hermes_tools import call_tool, ToolError\n"
            "for name in ('execute_code', 'clarify', 'delegate_task'):\n"
            "    try:\n        call_tool(name, code='print(1)', question='q?', goal='g')\n"
            "    except ToolError as e:\n        print(name, e.status, 'not available in execute_code' in str(e))\n")
    result, seen = _run(tmp_path, code)
    assert result["output"].splitlines() == [f"{name} unknown_tool True" for name in
                                             ("execute_code", "clarify", "delegate_task")], result
    assert result["tool_calls_made"] == 0
    assert all(program.calls == () for program in seen)


def test_a_disabled_toolset_is_out_of_reach_of_a_program(tmp_path: Path) -> None:
    """main f75b1d21b4 / 812b6f0f40: execute_code offers only the tools of the toolsets the conversation has."""
    code = ("import hermes_tools\nfrom hermes_tools import call_tool, ToolError\n"
            "print(hasattr(hermes_tools, 'terminal'), hasattr(hermes_tools, 'read_file'))\n"
            "try:\n    call_tool('terminal', command='echo reached')\nexcept ToolError as e:\n    print(e.status)\n")
    result = _dispatch(tmp_path, code, disabled=("terminal",))
    assert result["output"].splitlines() == ["False True", "unknown_tool"], result
    assert result["tool_calls_made"] == 0


def test_off_mode_also_leaves_a_disabled_toolset_out(tmp_path: Path) -> None:
    """The same rule with code mode off (main's seven functions): the description already omitted terminal; the
    script can neither import it nor send the call by hand."""
    code = ("import hermes_tools\nprint(hasattr(hermes_tools, 'terminal'), hasattr(hermes_tools, 'read_file'))\n"
            "print(hermes_tools._call('terminal', {'command': 'echo reached'}))\n")
    result = _dispatch(tmp_path, code, disabled=("terminal",), code_mode=False)
    lines = result["output"].splitlines()
    assert lines[0] == "False True" and "not available in execute_code" in lines[1], result
    assert "reached" not in result["output"] and result["tool_calls_made"] == 0


def test_a_nested_call_reaches_plugin_hooks_as_the_conversations_own(tmp_path: Path) -> None:
    """main 128820b70e / 0199d5261f: a call made from code carries the conversation's identity to hooks."""
    hooks = _Hooks()
    result = _dispatch(tmp_path, "from hermes_tools import terminal\nprint(terminal('echo hi')['output'].strip())\n",
                       hooks=hooks)
    assert result["output"].strip() == "hi", result
    nested = [entry for entry in hooks.before_calls if entry[2] == "terminal"]
    assert len(nested) == 1 and nested[0][0] == "s1" and nested[0][1].startswith("code_"), hooks.before_calls
    assert ("s1", "terminal") in hooks.after_calls


def test_a_failed_call_the_program_swallowed_is_still_reported(tmp_path: Path) -> None:
    """main 3e1bfb2935: a tool error the script caught and ignored is listed in the result's `tool_errors`."""
    code = ("from hermes_tools import read_file, ToolError\n"
            "try:\n    read_file('missing.txt')\nexcept ToolError:\n    pass\nprint('done')\n")
    result, seen = _run(tmp_path, code)
    assert result["status"] == "success" and result["output"].strip() == "done", result
    assert [error["tool"] for error in result["tool_errors"]] == ["read_file"], result
    assert seen[-1].calls[0].state.kind == "failed"


def test_long_output_keeps_its_head_and_its_tail(tmp_path: Path) -> None:
    """main a9241f3e3e: past the cap the output keeps both ends (an error at the end stays visible)."""
    code = "print('FIRST-LINE')\nfor i in range(20000):\n    print('x' * 20, i)\nprint('LAST-LINE')\n"
    result, _seen = _run(tmp_path, code)
    output = result["output"]
    assert output.startswith("FIRST-LINE") and output.rstrip().endswith("LAST-LINE"), output[-200:]
    assert len(output) < 60_000 and "truncated" in output.lower(), len(output)


def _ended(pid_file: Path) -> int:
    """A descriptor that becomes readable when the program's kernel process (pid in *pid_file*) has exited."""
    return os.pidfd_open(int(pid_file.read_text()))


class _HeldHook(_Hooks):
    """A plugin `tool.before` hook that holds a terminal call until the program's kernel is gone (its timeout
    killed it), so the call reaches the approval gate after the program's end."""

    def __init__(self, pid_file: Path) -> None:
        super().__init__()
        self.pid_file = pid_file

    def before(self, session_id: str, call_id: str, name: str, args: object) -> tuple[None, str]:
        if name == "terminal":
            ended = _ended(self.pid_file)
            try:
                select.select([ended], [], [], 60)
            finally:
                os.close(ended)
        return super().before(session_id, call_id, name, args)


def _asked_run(tmp_path: Path, code: str, host: object, hooks: _Hooks | None = None) -> tuple[threading.Thread, dict]:
    """execute_code in code mode with a person to ask (`Asking`, as a session builds it), on its own thread. The
    program's working directory has `build/` and a FIFO `ready`; its timeout is 1 s."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    (work / "build").mkdir(parents=True)
    os.mkfifo(work / "ready")
    (home / "config.yaml").write_text("code_execution:\n  code_mode: true\n  timeout: 1\napprovals:\n  mode: manual\n")
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    config = ConfigStore(home).load(lookup=environ.get)
    surface = build(SurfaceContext("cli", "fake-model", "custom", False, config, environ))
    call = ToolCall("call_1", "execute_code", json.dumps({"code": code}))
    turn = Cancel()
    asking = Asking(host=host, cancel=turn, emit=lambda _event: None, ids=itertools.count(), session_id="s1",
                    waits=HumanWaits(360.0))
    seen: list[Program] = []
    state = ConversationState(observe_program=seen.append)
    ctx = ToolContext(home=Home.at(home), cwd=work, environ=environ, config=config, session_id="s1", platform="cli",
                      state=state, cancel=turn, ask=asking.for_call(call), hooks=hooks)
    out: dict = {"seen": seen, "work": work, "turn": turn}

    def go() -> None:
        try:
            out["result"] = json.loads(run(call, surface, ctx).outcome.content)
        finally:
            state.close()

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread, out


_PID = "import os\nopen('pid', 'w').write(str(os.getpid()))\n"


def test_time_at_a_prompt_does_not_count_against_the_programs_timeout(tmp_path: Path) -> None:
    """A nested command waits for its approval while the program's own work runs past its 1 s timeout; the program
    neither ends nor loses its kernel while the person decides, and runs on once they allow it (Claude Code's rule
    for code mode: time at a prompt is not program time)."""
    opened: list[OpenQuestion] = []
    asked = threading.Event()

    def host(question: OpenQuestion) -> None:
        opened.append(question)
        asked.set()

    code = (_PID + "import threading, time\n"
            "def work():\n    time.sleep(2)\n    open('ready', 'w').write('x')\n"   # the program's own 2 s of work
            "threading.Thread(target=work).start()\n"
            "from hermes_tools import terminal\nterminal('rm -rf build')\nprint('after the prompt')\n")
    ready: int | None = None
    thread, out = _asked_run(tmp_path, code, host)
    try:
        ready = os.open(out["work"] / "ready", os.O_RDONLY | os.O_NONBLOCK)
        assert asked.wait(60), "the nested command was never put to the person"
        ended = _ended(out["work"] / "pid")
        try:   # the program's work is done (or, wrongly, its kernel was killed at the deadline)
            select.select([ready, ended], [], [], 60)
        finally:
            os.close(ended)
        opened[0].answer(ApprovalReply("once"))
        thread.join(60)
    finally:
        out["turn"].set("test over")
        thread.join(30)
        if ready is not None:
            os.close(ready)
    result = out["result"]
    assert result["status"] == "success" and result["output"].strip() == "after the prompt", result
    assert not (out["work"] / "build").exists()
    assert out["seen"][-1].state.kind == "succeeded"


def test_a_call_that_reaches_its_prompt_after_the_program_timed_out_is_not_asked_and_does_not_run(
        tmp_path: Path) -> None:
    """A hook holds a nested command until the program's timeout has killed its kernel: the program ends `timeout`,
    and the command is never put to the person nor run (no call acts after its program's end)."""
    opened: list[OpenQuestion] = []

    def host(question: OpenQuestion) -> None:   # a person who would allow it at once
        opened.append(question)
        question.answer(ApprovalReply("once"))

    code = _PID + "from hermes_tools import terminal\nterminal('rm -rf build')\n"
    thread, out = _asked_run(tmp_path, code, host, hooks=_HeldHook(tmp_path / "work" / "pid"))
    thread.join(60)
    assert not thread.is_alive()
    result = out["result"]
    assert result["status"] == "timeout", result
    assert opened == [] and (out["work"] / "build").exists()
    assert [c.state.kind for c in out["seen"][-1].calls] == ["interrupted"]


def test_a_program_that_fails_because_its_turn_was_stopped_ends_interrupted(tmp_path: Path) -> None:
    """A Stop lands while a program's command runs; the command ends, and the program's next line fails at once
    (its next call is refused, or it raises). The kernel can see that failure before it sees the Stop: the program
    still ends `interrupted` (a person stopped it), never `failed` (tests/e2e/test_rpc_code_mode.py's stop case
    went red this way under load)."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    (home / "config.yaml").write_text("code_execution:\n  code_mode: true\napprovals:\n  mode: off\n")
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    turn = Cancel()
    seen: list[Program] = []

    def observe(program: Program) -> None:
        seen.append(program)
        if any(c.tool == "terminal" and c.state.kind == "running" for c in program.calls):
            threading.Thread(target=turn.set).start()   # a person's Stop, from another thread as a surface sends it

    state = ConversationState(observe_program=observe)
    ctx = ToolContext(home=Home.at(home), cwd=work, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                      session_id="s1", platform="cli", state=state, call_id="call_1", cancel=turn)
    code = ("from hermes_tools import terminal\n"
            "terminal('sleep 30')\n"
            "raise RuntimeError('the line after the stopped command')\n")
    try:
        outcome = execute_code({"code": code}, ctx)
    finally:
        state.close()
    assert isinstance(outcome, ToolOutcome) and outcome.program is not None
    assert outcome.program.state.kind == "interrupted", (outcome.program.state, outcome.content)
    assert [c.state.kind for c in outcome.program.calls] == ["interrupted"]


def test_a_program_that_raised_after_its_turn_was_stopped_is_published_interrupted(tmp_path: Path) -> None:
    """The order the kernel cannot promise, made certain: the program's own error arrives first, then the run is
    told how it ended. The turn was stopped, so the program ended interrupted, not failed."""
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}
    (tmp_path / "config.yaml").write_text("code_execution:\n  code_mode: true\n")
    turn = Cancel()
    seen: list[Program] = []
    state = ConversationState(observe_program=seen.append)
    ctx = ToolContext(home=Home.at(tmp_path), cwd=tmp_path, environ=environ,
                      config=ConfigStore(tmp_path).load(lookup=environ.get), session_id="s1", platform="cli",
                      state=state, call_id="call_1", cancel=turn)
    program = ProgramRun(ctx, build(SurfaceContext("cli", "fake-model", "custom", False, ctx.config, environ)), 50)
    try:
        with program.attached():
            turn.set()
            ended = program.end("error", "RuntimeError: the line after the stopped command")
    finally:
        state.close()
    assert ended is not None and ended.state.kind == "interrupted" and seen[-1] == ended
