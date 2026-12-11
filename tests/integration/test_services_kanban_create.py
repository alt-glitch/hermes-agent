"""A new task's id is drawn again inside the create's transaction when a row already holds it.

An integration test rather than a property: the collision needs an id source that repeats, which only
the writer's `ids` collaborator can give (`t_` + 8 random hex digits collide once in about 4 billion)."""

import itertools
import time
from pathlib import Path

import pytest

from hermes.core.ids import TaskId
from hermes.core.units import epoch_seconds
from hermes.store.kanban import open_board
from hermes.store.kanban_transaction import KanbanRefused
from hermes.store.kanban_writes import BoardWriter


def test_a_colliding_id_is_drawn_again(tmp_path: Path) -> None:
    store = open_board(tmp_path / "kanban.db")
    drawn = iter([TaskId("t_00000001"), TaskId("t_00000001"), TaskId("t_00000001"), TaskId("t_00000002")])
    writer = BoardWriter(store.db, ids=lambda: next(drawn))
    now = epoch_seconds(time.time())
    first = writer.create("first", now)
    second = writer.create("second", now)
    assert (first, second) == ("t_00000001", "t_00000002")
    assert [t.title for t in sorted(store.tasks(), key=lambda t: t.id)] == ["first", "second"]
    store.close()


def test_a_source_that_only_repeats_is_refused_not_looped(tmp_path: Path) -> None:
    store = open_board(tmp_path / "kanban.db")
    writer = BoardWriter(store.db, ids=lambda: TaskId("t_0000000a"))
    now = epoch_seconds(time.time())
    writer.create("first", now)
    with pytest.raises(KanbanRefused, match="no free task id"):
        writer.create("second", now)
    assert [t.title for t in store.tasks()] == ["first"]
    store.close()


def test_ids_are_unique_over_many_creates(tmp_path: Path) -> None:
    store = open_board(tmp_path / "kanban.db")
    writer = BoardWriter(store.db)
    now = epoch_seconds(time.time())
    made = {writer.create(f"t{n}", now) for n in itertools.repeat(0, 200)}
    assert len(made) == 200
    store.close()
