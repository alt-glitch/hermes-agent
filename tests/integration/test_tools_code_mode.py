"""Code mode through the real execute_code handler and a real interpreter: a program's calls take the same approval
path a direct call takes (an `approvals.deny` rule and the hardline floor refuse a nested command, which the program
catches as `ToolError`), the call budget refuses at the call site, any tool of the conversation is reachable by name,
and the run is published as values whose calls each end once."""

import json
import os
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.program import Program, ProgramCallFailed
from hermes.tools.exec.code.handler import execute_code
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("linux")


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
        return json.loads(execute_code({"code": code}, ctx)), seen
    finally:
        state.close()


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
