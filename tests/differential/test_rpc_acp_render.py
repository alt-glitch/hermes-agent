"""What an editor is shown for a tool call, an approval, a clarifying question and a replayed
transcript, against what `main`'s ACP adapter renders for the same input (its own helpers, run in
the baseline interpreter and serialized the way its ACP SDK puts them on the wire).

The functions compared are private to `hermes.rpc.acp`: the whole-process e2e test cannot make the
engine on this branch ask an approval or run every tool, so the rendering is judged here, case by
case. Known differences are listed in `KNOWN` with the reason."""

import json
from typing import Any

import pytest
from acp.schema import RequestPermissionRequest, SessionNotification
from acp.utils import serialize_params
from baseline import requires_baseline, run_baseline

from hermes.rpc.acp import questions, sessions, tool_calls
from hermes.rpc.acp.turn import Update
from hermes.rpc.types import (
    ApprovalPrompt,
    ClarifyPrompt,
    ClarifyQuestion,
    Message,
    MessageId,
    PromptId,
    ReasoningPart,
    TextPart,
    ToolCallId,
    ToolCallPart,
    ToolResultPart,
    TurnId,
)

TERMINAL_OK = json.dumps({"output": "hello-from-tool", "exit_code": 0, "error": None})
STARTS = [
    ("terminal", {"command": "echo hello-from-tool"}),
    ("read_file", {"path": "/tmp/x.py", "offset": 3}),
    ("read_file", {"path": "/tmp/x.py", "offset": 3, "limit": 10}),
    ("write_file", {"path": "/tmp/x.py", "content": "hi"}),
    ("my_plugin", {"a": 1}),
    ("my_plugin", {}),
    ("web_search", {"query": "cats"}),
    ("todo", {"todos": [{"id": "1", "content": "a", "status": "pending"}]}),
    ("memory", {"action": "add", "target": "user", "content": "likes tea"}),
    ("search_files", {"pattern": "foo", "path": "src"}),
    ("execute_code", {"code": "print(1)"}),
    ("skill_view", {"name": "git"}),
    ("session_search", {"query": "last week"}),
    ("delegate_task", {"goal": "find the bug"}),
    ("delegate_task", {"tasks": [{"goal": "one"}, {"goal": "two"}]}),
    ("session_search", {"query": "a much longer query than twenty-five characters"}),
    ("patch", {"path": "a.py", "old_string": "x", "new_string": "y"}),
    ("browser_navigate", {"url": "https://example.com"}),
]
FINISHES = [
    ("terminal", TERMINAL_OK, {"command": "echo hello-from-tool"}, False),
    ("terminal", json.dumps({"output": "", "exit_code": 2}), {"command": "false"}, False),
    ("my_plugin", "plain text", {"a": 1}, False),
    ("my_plugin", json.dumps({"status": "ok", "n": 2}), {"a": 1}, False),
    ("my_plugin", "boom", {}, True),
    ("my_plugin", json.dumps({"items": [1, 2], "nested": {"k": "v"}}), {}, False),
    ("read_file", json.dumps({"content": "1|a\n2|b", "total_lines": 2}), {"path": "/tmp/x.py"}, False),
    ("write_file", json.dumps({"success": True, "message": "wrote 2 bytes"}), {"path": "/tmp/x.py"}, False),
    ("todo", json.dumps({"todos": [{"id": "1", "content": "a", "status": "in_progress"}]}), {}, False),
    ("terminal", "Error executing tool 'terminal': boom", {"command": "x"}, False),
    ("my_plugin", json.dumps({"results": [{"title": "A", "id": 1, "url": "u"}, {"x": 1, "y": [1, 2]}]}), {}, False),
    ("my_plugin", json.dumps([{"name": "a"}, "b", [1, 2]]), {}, False),
    ("my_plugin", json.dumps({"deep": {"a": {"b": {"c": {"d": 1}}}}, "success": True, "content": "body"}), {}, False),
    ("web_extract", json.dumps({"results": [{"url": "u", "error": "404"}]}), {"urls": ["u"]}, False),
    ("search_files", json.dumps({"files": ["a.py", "b.py"], "total_count": 2}), {"pattern": "x"}, False),
    ("execute_code", json.dumps({"exit_code": 0, "output": "1"}), {"code": "print(1)"}, False),
    ("search_files", json.dumps({"matches": [{"path": "a.py", "line": 3, "content": "x  = 1"}], "total_count": 1}),
     {"pattern": "x"}, False),
    ("web_search", json.dumps({"data": {"web": [{"title": "T", "url": "u", "description": "d"}]}}), {"query": "q"},
     False),
    ("memory", json.dumps({"success": True, "message": "ok", "entry_count": 3}),
     {"action": "add", "target": "user", "content": "likes tea"}, False),
    ("memory", json.dumps({"success": False, "error": "no match", "matches": ["a", "b"]}),
     {"action": "replace", "old_text": "zz"}, False),
    ("process", json.dumps({"processes": [{"session_id": "p1", "status": "running", "pid": 4, "command": "sleep 9"}]}),
     {"action": "list"}, False),
    ("process", json.dumps({"status": "exited", "exit_code": 0, "output": "done"}), {"action": "wait"}, False),
    ("delegate_task", json.dumps({"results": [{"task_index": 0, "status": "completed", "summary": "fixed",
                                               "tool_trace": [{"tool": "terminal"}]}], "total_duration_seconds": 3}),
     {"goal": "g"}, False),
    ("todo", json.dumps({"todos": [{"id": "1", "content": "a", "status": "completed"},
                                   {"id": "2", "content": "b", "parent": "1"}],
                         "summary": {"completed": 1, "pending": 1}}), {}, False),
    ("read_file", "not json at all", {"path": "x"}, False),
    ("process", "plain", {"action": "poll"}, False),
]


def wire(update: Update) -> dict[str, Any]:
    """An update as the SDK puts it on the wire (the serialization `main`'s side goes through)."""
    return serialize_params(SessionNotification(session_id="S", update=update))["update"]


def card(question: questions.Question) -> dict[str, Any]:
    assert isinstance(question, questions.Card)
    return serialize_params(RequestPermissionRequest(session_id="S", tool_call=question.tool_call,
                                                     options=list(question.options)))


# Cases whose difference is deliberate, with the reason.
KNOWN: dict[str, str] = {}

MAIN = r"""
import json, sys
sys.path.insert(0, ".")
from acp.utils import serialize_params
from acp.schema import SessionNotification, RequestPermissionRequest
from acp_adapter.tools import build_tool_start, build_tool_complete
from acp_adapter.events import _build_plan_update_from_todo_result
from acp_adapter.permissions import _build_permission_options, _build_permission_tool_call
from acp_adapter.elicitation import build_clarify_elicitation, build_clarify_permission
from acp_adapter.server import _history_replay_updates
cases = json.load(sys.stdin)
up = lambda u: serialize_params(SessionNotification(session_id="S", update=u))["update"]
out = {"starts": [up(build_tool_start(f"c{i}", n, a)) for i, (n, a) in enumerate(cases["starts"])],
       "finishes": [up(build_tool_complete(f"c{i}", n, result=r, function_args=a, is_error=e))
                    for i, (n, r, a, e) in enumerate(cases["finishes"])],
       "plan": up(_build_plan_update_from_todo_result(cases["todo"]))}
opts = [o for o in _build_permission_options(allow_permanent=True, allow_session=True)]
out["approval"] = serialize_params(RequestPermissionRequest(
    session_id="S", tool_call=_build_permission_tool_call("rm -rf /tmp/x", "recursive delete"), options=opts))
out["form"] = build_clarify_elicitation("S", {"question": "Which?", "choices": ["a", "b"], "prompt_id": "p1"})
call, options, _ = build_clarify_permission({"question": "Which?", "choices": ["a", "b"], "prompt_id": "p1"})
out["card"] = serialize_params(RequestPermissionRequest(session_id="S", tool_call=call, options=options))
out["replay"] = [up(u) for u in _history_replay_updates(cases["history"])]
print(json.dumps(out))
"""

HISTORY = [
    {"role": "user", "content": "Run echo."},
    {"role": "assistant", "content": "", "reasoning": "think", "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "terminal", "arguments": '{"command": "echo hi"}'}}]},
    {"role": "tool", "tool_call_id": "call_1", "tool_name": "terminal", "content": TERMINAL_OK},
    {"role": "assistant", "content": "The tool printed hi."},
]


@pytest.fixture(scope="module")
def main() -> dict[str, Any]:
    todo = json.dumps({"todos": [{"id": "1", "content": "a", "status": "in_progress"},
                                 {"id": "2", "content": "b", "status": "cancelled"}]})
    return run_baseline(MAIN, {"starts": STARTS, "finishes": FINISHES, "todo": todo, "history": HISTORY}) | {
        "todo": todo}


@requires_baseline
@pytest.mark.parametrize("index", range(len(STARTS)))
def test_a_running_tool_card_matches_main(main: dict[str, Any], index: int) -> None:
    name, args = STARTS[index]
    if f"start:{name}" in KNOWN:
        pytest.skip(KNOWN[f"start:{name}"])
    assert wire(tool_calls.started(f"c{index}", name, args)) == main["starts"][index]


@requires_baseline
@pytest.mark.parametrize("index", range(len(FINISHES)))
def test_a_finished_tool_card_matches_main(main: dict[str, Any], index: int) -> None:
    name, result, args, is_error = FINISHES[index]
    if f"finish:{name}:{index - next(i for i, f in enumerate(FINISHES) if f[0] == name)}" in KNOWN:
        pytest.skip("known difference")
    assert wire(tool_calls.finished(f"c{index}", name, result, args, is_error=is_error)) == main["finishes"][index]


@requires_baseline
def test_the_plan_panel_matches_main(main: dict[str, Any]) -> None:
    panel = tool_calls.plan(main["todo"])
    assert panel is not None and wire(panel) == main["plan"]


@requires_baseline
def test_an_approval_card_matches_main(main: dict[str, Any]) -> None:
    prompt = ApprovalPrompt(id=PromptId("p1"), turn=TurnId("t"), call=None, title="recursive delete",
                            detail="rm -rf /tmp/x")
    shown = card(questions.approval(prompt))
    expected = main["approval"]
    ident = shown["toolCall"]["toolCallId"]
    assert ident.startswith("perm-check-")
    assert shown == expected | {"toolCall": expected["toolCall"] | {"toolCallId": ident}}


@requires_baseline
def test_a_clarifying_question_matches_main_as_a_form_and_as_a_card(main: dict[str, Any]) -> None:
    prompt = ClarifyPrompt(id=PromptId("p1"), turn=TurnId("t"),
                           questions=(ClarifyQuestion(id="q0", question="Which?", choices=("a", "b")),))
    (form,) = questions.clarify("S", prompt, form=True)
    (asked,) = questions.clarify("S", prompt, form=False)
    assert isinstance(form, questions.Form) and form.params == main["form"]
    assert card(asked) == main["card"]


@requires_baseline
def test_a_replayed_transcript_matches_main(main: dict[str, Any]) -> None:
    messages = [
        Message(id=MessageId("u"), role="user", parts=(TextPart(text="Run echo."),), created_at=0),
        Message(id=MessageId("a"), role="assistant", created_at=0, parts=(
            ReasoningPart(text="think"),
            ToolCallPart(call=ToolCallId("call_1"), name="terminal", arguments='{"command": "echo hi"}'))),
        Message(id=MessageId("t"), role="tool", created_at=0, parts=(
            ToolResultPart(call=ToolCallId("call_1"), name="terminal", content=TERMINAL_OK),)),
        Message(id=MessageId("b"), role="assistant", parts=(TextPart(text="The tool printed hi."),), created_at=0),
    ]
    assert [wire(u) for u in sessions.updates_of(messages)] == main["replay"]
