"""A parallel round's deadline, as `main` keeps it (harness 36; `main` agent/tool_executor.py `_ConcurrentBatch`,
c1784e9093, 22a137ed40).

A call that never returns no longer holds the round: at `timeouts.tools.concurrent_batch` seconds it is answered in
`main`'s words while the call beside it keeps its real result, and the turn goes on. One scripted `hermes -z`
conversation runs through both trees with the MCP stand-in's `hang` tool (its server allows parallel calls and sets
no `timeout` of its own, which would make `main` run the call alone); the results the model reads must be the same.

The setting itself is read as `main` reads it (`agent/deadline.py` `resolve_timeout`): the config's value, else the
`HERMES_CONCURRENT_TOOL_TIMEOUT_S` bridge, else 420; 0 or less turns it off; a value that is no number falls through.
"""

import itertools
import math
import sys
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.core.config.store import Config
from hermes.tools.registry import deadline

SERVER = Path(__file__).resolve().parents[1] / "integration" / "mcp_servers" / "server.py"

STEPS = [
    {"tool_calls": [{"name": "tool_call", "arguments": {"calls": [{"name": "mcp__test__hang", "arguments": {}}]}},
                    {"name": "read_file", "arguments": {"path": "a.txt"}}]},
    {"text": "done"},
]


def prepare(work: Path) -> None:
    (work / "a.txt").write_text("A\n")


@pytest.mark.platforms("linux")
@pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")
def test_a_call_that_never_returns_is_answered_timed_out_beside_its_siblings_result_as_main(tmp_path: Path) -> None:
    config = ("approvals:\n  mode: off\ntimeouts:\n  tools:\n    concurrent_batch: 2\n"
              f"mcp_servers:\n  test:\n    command: {sys.executable}\n"
              f'    args: ["{SERVER}", "--mode", "tools,hang"]\n    supports_parallel_tool_calls: true\n')
    main = oneshot.invoke("main", tmp_path, "go", STEPS, config, prepare)
    ours = oneshot.invoke("ours", tmp_path, "go", STEPS, config, prepare)
    assert ours[0] == main[0] == 0, (main, ours)
    theirs = [str(m["content"]) for m in main[2][-1]["messages"] if m.get("role") == "tool"]
    mine = [str(m["content"]) for m in ours[2][-1]["messages"] if m.get("role") == "tool"]
    assert "Error executing tool 'mcp__test__hang': timed out after 2.0s" in theirs[0], theirs
    assert '"content": "1|A"' in theirs[1], theirs
    assert mine == theirs
    assert ours[1] == main[1] == "done\n"


@pytest.mark.platforms("linux")
@pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")
def test_a_call_whose_server_allows_it_longer_runs_alone_as_main(tmp_path: Path) -> None:
    """A server's own `timeout` above the segment's deadline makes its call a barrier: it runs by itself, after the
    call before it, and keeps its real answer (`main` f30020ed5e, `_requires_extended_tool_deadline`)."""
    steps = [{"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}},
                             {"name": "tool_call",
                              "arguments": {"calls": [{"name": "mcp__test__slow", "arguments": {"seconds": 2}}]}}]},
             {"text": "done"}]
    config = ("approvals:\n  mode: off\ntimeouts:\n  tools:\n    concurrent_batch: 1\n"
              f"mcp_servers:\n  test:\n    command: {sys.executable}\n"
              f'    args: ["{SERVER}", "--mode", "tools"]\n    supports_parallel_tool_calls: true\n    timeout: 30\n')
    main = oneshot.invoke("main", tmp_path, "go", steps, config, prepare)
    ours = oneshot.invoke("ours", tmp_path, "go", steps, config, prepare)
    assert ours[0] == main[0] == 0, (main, ours)
    theirs = [str(m["content"]) for m in main[2][-1]["messages"] if m.get("role") == "tool"]
    mine = [str(m["content"]) for m in ours[2][-1]["messages"] if m.get("role") == "tool"]
    assert '"content": "1|A"' in theirs[0] and theirs[1] == '{"result": "slept"}', theirs
    assert mine == theirs


@pytest.mark.platforms("linux")
@pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")
def test_a_call_run_alone_has_its_own_deadline_and_a_command_keeps_its_timeout_as_main(tmp_path: Path) -> None:
    """`timeouts.tools.sequential_call` bounds a call run alone (`main` ededa8c4f1); a foreground command's deadline
    clears its own timeout + 5 s, so the command's own limit answers with what it printed (`main` e1ac37eba1)."""
    steps = [{"tool_calls": [{"name": "tool_call", "arguments": {"calls": [{"name": "mcp__test__hang",
                                                                           "arguments": {}}]}}]},
             {"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 3; echo slept"}}]},
             {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo started; sleep 8; echo late",
                                                                "timeout": 1}}]},
             {"text": "done"}]
    config = ("approvals:\n  mode: off\ntimeouts:\n  tools:\n    sequential_call: 2\n"
              f"mcp_servers:\n  test:\n    command: {sys.executable}\n"
              f'    args: ["{SERVER}", "--mode", "tools,hang"]\n')
    main = oneshot.invoke("main", tmp_path, "go", steps, config, prepare)
    ours = oneshot.invoke("ours", tmp_path, "go", steps, config, prepare)
    assert ours[0] == main[0] == 0, (main, ours)
    theirs = [str(m["content"]) for m in main[2][-1]["messages"] if m.get("role") == "tool"]
    mine = [str(m["content"]) for m in ours[2][-1]["messages"] if m.get("role") == "tool"]
    assert "timed out after 2.0s" in theirs[0] and "slept" in theirs[1] and "started" in theirs[2], theirs
    assert mine == theirs


MAIN = """
import json, os, sys
import agent.deadline as resolver
from agent.tool_executor import _resolve_concurrent_tool_timeout
answers = []
for timeouts, env in json.load(sys.stdin):
    resolver._timeouts_section = lambda timeouts=timeouts: timeouts
    os.environ.pop("HERMES_CONCURRENT_TOOL_TIMEOUT_S", None)
    if env is not None:
        os.environ["HERMES_CONCURRENT_TOOL_TIMEOUT_S"] = env
    answers.append(_resolve_concurrent_tool_timeout())
print(json.dumps(answers))
"""

VALUES: list[object] = [None, 5, 2.5, "7", " 9 ", 0, -3, "0", True, False, "nan", "inf", 1e12, "soon", [3], {"a": 1}]
ENV: list[str | None] = [None, "11", " 4.5 ", "0", "-1", "nan", "later", ""]


def _cases() -> list[tuple[dict[str, object], str | None]]:
    cases: list[tuple[dict[str, object], str | None]] = []
    for value, env in itertools.product(VALUES, ENV):
        cases.append(({} if value is None else {"tools": {"concurrent_batch": value}}, env))
    cases += [({"tools": 5}, None), ({"tools": None}, "3"), ({"tools": {"sequential_call": 8}}, None)]
    return cases


@requires_baseline
def test_the_setting_reads_as_mains() -> None:
    cases = _cases()
    theirs = run_baseline(MAIN, cases)
    mine = [deadline.limit(Config({"timeouts": timeouts}), {} if env is None else {deadline.BATCH_ENV: env})
            for timeouts, env in cases]
    assert len(theirs) == len(mine) == len(cases)
    differ = [(case, main_answer, our_answer) for case, main_answer, our_answer in zip(cases, theirs, mine, strict=True)
              if not (main_answer == our_answer or (main_answer is not None and our_answer is not None
                                                    and math.isclose(main_answer, our_answer)))]
    assert not differ
