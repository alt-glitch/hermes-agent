"""The `todo_list` tool through a real `ToolContext`: one list per conversation, revisions that
move only on a change, refused writes that leave the list alone, and the post-compaction row."""

import json
import os
from pathlib import Path
from typing import Any

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.knowledge.todo.handler import INJECTION_HEADER, board, todo_list
from hermes.tools.registry.types import ConversationState, ToolContext


def _ctx(home: Path) -> ToolContext:
    home.mkdir(exist_ok=True)
    environ = {"HOME": str(home), "PATH": os.environ.get("PATH", "")}
    return ToolContext(home=Home.at(home), cwd=home, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="s", platform="cli", state=ConversationState())


def _call(ctx: ToolContext, **args: Any) -> dict[str, Any]:
    return json.loads(todo_list(args, ctx))


PLAN = [{"id": "1", "content": "Read", "status": "completed"}, {"id": "2", "content": "Write", "status": "pending"},
        {"id": "3", "content": "Test", "status": "in_progress"}]


def test_each_conversation_has_its_own_list(tmp_path: Path) -> None:
    first, second = _ctx(tmp_path / "home"), _ctx(tmp_path / "home")
    _call(first, todos=PLAN)
    assert _call(second) == {"todos": [], "revision": 0,
                             "summary": {"total": 0, "pending": 0, "in_progress": 0, "completed": 0, "cancelled": 0}}
    assert [t["id"] for t in _call(first)["todos"]] == ["1", "3", "2"]  # the active step moves ahead
    assert not any((tmp_path / "home").iterdir())  # the list never touches the disk


def test_revision_moves_only_when_the_list_changes(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path / "home")
    assert _call(ctx, todos=PLAN)["revision"] == 1
    assert _call(ctx, todos=PLAN)["revision"] == 1
    assert _call(ctx, todos=[{"id": "2", "status": "completed"}], merge=True)["revision"] == 2
    refused = _call(ctx, todos=[{"id": "4", "content": "New"}, {"id": "5", "content": " "}], merge=True)
    assert refused == {"error": "Todo item '5' has empty or missing content. "
                                "Each item must have a non-empty description."}
    assert _call(ctx)["revision"] == 2 and len(_call(ctx)["todos"]) == 3


def test_a_merge_skips_items_it_cannot_match(tmp_path: Path) -> None:
    """Intended difference: `main` raises on a non-object item in a merge, after it has already
    changed the items before it."""
    ctx = _ctx(tmp_path / "home")
    _call(ctx, todos=PLAN)
    after = _call(ctx, todos=[{"id": "2", "status": "in_progress"}, "junk", {"content": "no id"}], merge=True)
    assert [(t["id"], t["status"]) for t in after["todos"]] == [("1", "completed"), ("3", "in_progress"),
                                                                ("2", "in_progress")]


def test_the_compaction_row_keeps_active_work_and_its_parents(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path / "home")
    _call(ctx, todos=[{"id": "p", "content": "Phase", "status": "completed"},
                      {"id": "c", "content": "Sub", "status": "pending", "parent": "p"},
                      {"id": "d", "content": "Done", "status": "completed"}])
    expected = f"{INJECTION_HEADER}\n- [x] p. Phase (completed)\n  - [ ] c. Sub (pending)"
    assert board(ctx.state).injection_text() == expected
    _call(ctx, todos=[{"id": "c", "status": "cancelled"}], merge=True)
    assert board(ctx.state).injection_text() is None


def test_a_list_past_the_cap_says_what_it_dropped(tmp_path: Path) -> None:
    """Harness item 6: past 256 items `main` drops the rest without a word, and the model believes they are kept.
    The answer names the cap, how many were kept and how many dropped; a list within the cap says nothing."""
    ctx = _ctx(tmp_path / "home")
    many = [{"id": str(n), "content": f"step {n}", "status": "pending"} for n in range(300)]
    answer = _call(ctx, todos=many)
    assert answer["summary"]["total"] == 256
    assert answer["dropped"] == ("The list holds at most 256 items: kept the first 256 of 300, dropped 44. "
                                 "Finish or remove items before adding more.")
    assert "dropped" not in _call(ctx, todos=PLAN) and "dropped" not in _call(ctx)
