"""`kanban.move` (the RPC's drag of a card) on a real board file: the manual matrix decides what may be
asked, the verb behind the target keeps its own gates, and every refusal is typed."""

import time
from pathlib import Path

import pytest

from hermes.core.units import epoch_seconds
from hermes.kanban.boards import Boards
from hermes.kanban.moves import MoveFailed, MoveRequest, move_task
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
        return move_task(Boards.at(tmp_path, {}), MoveRequest(board=None, task=task, status=status)).status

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
        move_task(Boards.at(tmp_path, {}), MoveRequest(board="nope", task=loose, status="todo"))
    assert no_board.value.kind == "not_found"


def test_drag_cannot_release_a_newer_worker(tmp_path: Path) -> None:
    from hermes.store.kanban_workflow import ClaimLock
    from hermes.store.kanban_writes import MoveRefused

    store = open_board(tmp_path / "kanban.db")
    try:
        now = epoch_seconds(time.time())
        writer = BoardWriter(store.db)
        task = writer.create("dispatch me", now)
        seen = store.task(task)
        assert seen is not None
        claimed = writer.claim(task, ClaimLock("test:1"), now)
        assert claimed is not None
        with pytest.raises(MoveRefused, match="changed meanwhile"):
            BoardWriter(store.db, expected=seen).archive(task, now)
        assert writer.renew(claimed, now) is not None
        assert store.runs(task)[0].ended_at is None
    finally:
        store.close()


def test_reclaim_records_the_run_and_clears_its_worker(tmp_path: Path) -> None:
    from hermes.store.kanban_workflow import ClaimLock

    store = open_board(tmp_path / "kanban.db")
    try:
        now = epoch_seconds(time.time())
        writer = BoardWriter(store.db)
        task = writer.create("dispatch me", now)
        claimed = writer.claim(task, ClaimLock("test:1"), now)
        assert claimed is not None
        writer.adopt(claimed, 1234, "unverified", now)
        moved = move_task(Boards.at(tmp_path, {}), MoveRequest(None, task, "triage"))
        assert moved.status == "triage"
        assert moved.worker_pid is None and moved.worker_started_at is None
        assert store.runs(task)[0].outcome == "reclaimed"
        assert store.events(task)[-1].run_id == claimed.run
    finally:
        store.close()
