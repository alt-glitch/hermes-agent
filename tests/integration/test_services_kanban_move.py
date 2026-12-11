"""`kanban.move` (the RPC's drag of a card) on a real board file: the manual matrix decides what may be
asked, the verb behind the target keeps its own gates, and every refusal is typed."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from hermes.core.units import epoch_seconds
from hermes.services.kanban.moves import MoveFailed, MoveRequest, move_task
from hermes.store.kanban import open_board
from hermes.store.kanban_workflow import Start
from hermes.store.kanban_writes import BoardWriter


def _board(root: Path) -> tuple[str, str, str]:
    store = open_board(root / "kanban.db")
    writer = BoardWriter(store.db)
    now = epoch_seconds(time.time())
    parent = writer.create("parent", now, assignee="w1")
    child = writer.create("child", now, parents=[parent])
    loose = writer.create("loose", now, start=Start.TRIAGE)
    store.close()
    return parent, child, loose


def test_moves_go_through_the_verbs(tmp_path: Path) -> None:
    parent, child, loose = _board(tmp_path)

    def move(task: str, status: str) -> str:
        return move_task(tmp_path, {}, MoveRequest(board=None, task=task, status=status)).status

    with pytest.raises(MoveFailed) as refused:
        move(child, "ready")
    assert refused.value.kind == "refused"  # its parent is not done
    with pytest.raises(MoveFailed) as matrix:
        move(child, "done")
    assert matrix.value.kind == "invalid"  # `main`'s matrix: a todo card is not dragged to done
    with pytest.raises(MoveFailed) as empty:
        move(parent, "done")
    assert empty.value.kind == "refused"  # no evidence: `kanban complete` would refuse it too
    assert move(loose, "todo") == "ready"  # no parents: todo and ready are the parents' call
    assert move(parent, "blocked") == "blocked"
    assert move(parent, "archived") == "archived"
    assert move(child, "triage") == "triage"
    with pytest.raises(MoveFailed) as unknown:
        move("t_00000000", "ready")
    assert unknown.value.kind == "not_found"
    with pytest.raises(MoveFailed) as invalid:
        move(loose, "sideways")
    assert invalid.value.kind == "invalid"
    with pytest.raises(MoveFailed) as no_board:
        move_task(tmp_path, {}, MoveRequest(board="nope", task=loose, status="todo"))
    assert no_board.value.kind == "not_found"
