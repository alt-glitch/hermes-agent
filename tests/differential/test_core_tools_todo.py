"""The `todo_list` tool answers what `main`'s answers, call for call, and the list it keeps renders
the same post-compaction row and restores from a snapshot the same way."""

import json
import os
from pathlib import Path
from typing import Any

import pytest
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.todo.handler import board, todo_list
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = pytest.mark.platforms("posix")


def _item(i: Any, content: Any = "step", status: Any = "pending", **extra: Any) -> dict[str, Any]:
    return {"id": i, "content": content, "status": status, **extra}


SCENARIOS: dict[str, list[dict[str, Any]]] = {
    "plan-and-progress": [
        {},
        {"todos": [_item("1", "Read the code"), _item("2", "Write tests"), _item("3", "Ship", "in_progress")]},
        {"todos": [_item("1", "Read the code"), _item("2", "Write tests"), _item("3", "Ship", "in_progress")]},
        {"todos": [{"id": "1", "status": "completed"}, {"id": "4", "content": "Celebrate"}], "merge": True},
        {"todos": [{"id": "2", "content": "  Write more tests ", "status": "IN_PROGRESS"}], "merge": True},
        {"todos": [{"id": "2", "status": "bogus"}, {"content": "no id"}], "merge": True},
        {"todos": [{"id": "9"}], "merge": True},
        {"todos": [_item("a", "   ")]},
        {"todos": "1. do it"},
        {},
    ],
    "nesting": [
        {"todos": [_item("p", "Phase"), _item("c1", "Child", "in_progress", parent="p"),
                   _item("c2", "Done child", "completed", parent="p"), _item("x", "Orphan", parent="nope"),
                   _item("s", "Self", parent="s")]},
        {"todos": [{"id": "p", "status": "completed"}, {"id": "x", "parent": "c1"}], "merge": True},
        {"todos": [{"id": "c1", "parent": "x"}], "merge": True},
        {"todos": [{"id": "c1", "parent": ""}], "merge": True},
    ],
    "cycles": [
        {"todos": [_item("a", parent="b"), _item("b", parent="c"), _item("c", parent="a"), _item("d", parent="a")]},
        {"todos": [_item("a", "A", "in_progress", parent="b"), _item("b", "B", parent="a")]},
    ],
    "odd-items": [
        {"todos": ["junk", _item("", "blank id"), _item(None, None, None), _item("1", "first"), _item("1", "again"),
                   _item(" 2 ", 42, " Completed "), _item("3", "x" * 5000), _item("4", "Ünïcødé ✓", "cancelled")]},
        {"todos": [_item(str(i), f"item {i}") for i in range(300)]},
    ],
    "lift": [
        {"todos": [_item("1"), _item("2", "done", "completed"), _item("3", "now", "in_progress"),
                   _item("4", "also now", "in_progress")]},
        {"todos": [_item("1", status="in_progress"), _item("2")]},
        {"todos": [_item("1"), _item("2", status="in_progress")], "merge": True},
    ],
}
SNAPSHOTS = [
    ([_item("1", "a"), _item("2", "b", "in_progress", parent="1")], 7),
    ([_item("1", "a", "completed")], "3"),
    ([_item("1", "a", parent="1")], None),
    ([], "x"),
]

MAIN = r'''
import json, sys
from tools.todo_tool import TodoStore, todo_tool
payload = json.load(sys.stdin)
out = {}
for name, calls in payload["scenarios"].items():
    store = TodoStore()
    results = [todo_tool(todos=a.get("todos"), merge=a.get("merge", False), store=store) for a in calls]
    out[name] = {"results": results, "injection": store.format_for_injection()}
restored = []
for todos, revision in payload["snapshots"]:
    store = TodoStore()
    store.restore(todos, revision=revision)
    restored.append([todo_tool(store=store), store.format_for_injection()])
out["__restored__"] = restored
print(json.dumps(out))
'''


def _ctx(root: Path) -> ToolContext:
    environ = {"HOME": str(root), "PATH": os.environ.get("PATH", "")}
    return ToolContext(home=Home.at(root), cwd=root, environ=environ, config=ConfigStore(root).load(lookup=environ.get),
                       session_id="s", platform="cli", state=ConversationState())


def _intended(args: dict[str, Any], theirs: str) -> str:
    """`main`'s answer as the rewrite means to give it (REASONS row "`todo` given more than 256 items"): a list
    that asked for more than the cap gains `dropped`, every other byte `main`'s. Only replacing calls reach the cap
    in these scenarios; the count asked is the distinct ids, as both sides keep the last item per id."""
    given = args.get("todos")
    if args.get("merge") or not isinstance(given, list):
        return theirs
    asked = len({item.get("id") if isinstance(item, dict) else None for item in given})
    if asked <= 256:
        return theirs
    words = (f"The list holds at most 256 items: kept the first 256 of {asked}, dropped {asked - 256}. "
             "Finish or remove items before adding more.")
    assert theirs.endswith("}")
    return f"{theirs[:-1]}, \"dropped\": {json.dumps(words, ensure_ascii=False)}}}"


@requires_baseline
def test_todo_calls_answer_what_main_does(tmp_path: Path) -> None:
    theirs = run_baseline(MAIN, {"scenarios": SCENARIOS, "snapshots": SNAPSHOTS}, home=str(tmp_path / "main-home"))
    for name, calls in SCENARIOS.items():
        ctx = _ctx(tmp_path)
        ours = [todo_list(args, ctx) for args in calls]
        for i, (args, got, want) in enumerate(zip(calls, ours, theirs[name]["results"], strict=True)):
            assert got == _intended(args, want), (name, i)
        assert board(ctx.state).injection_text() == theirs[name]["injection"], name
    for (todos, revision), (want_read, want_injection) in zip(SNAPSHOTS, theirs["__restored__"], strict=True):
        ctx = _ctx(tmp_path)
        board(ctx.state).restore(todos, revision)
        assert (todo_list({}, ctx), board(ctx.state).injection_text()) == (want_read, want_injection)
