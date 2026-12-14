"""A long-lived owner (the gateway's notifier, the dispatcher) reconciles a board once per file, as `main` does.

`main` runs its kanban init pass once per file per process (`hermes_cli/kanban_db_connect.py`
`_INITIALIZED_FILES`): the file is named by (st_dev, st_ino, PRAGMA schema_version), so a board restored at the
same path (a new inode, 1be2525104) or changed by another process's DDL (a new schema cookie) is reconciled
again. Here the memory is an owner object, `hermes.store.kanban.Reconciled`, passed to `open_board`.
"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_store_boards import OLD_BOARD

from hermes.core.home import Home
from hermes.kanban.boards import Boards
from hermes.rpc import assembly
from hermes.rpc import kanban_types as kt
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files, kanban
from hermes.rpc.server import Call, Connection
from hermes.store.kanban import Reconciled, open_board


def _kinds(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as conn:
        return [kind for (kind,) in conn.execute("SELECT kind FROM task_events ORDER BY id")]


def _indexes(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as conn:
        return {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'"
                                                 " AND name NOT LIKE 'sqlite_%'")}


def test_a_board_restored_at_the_same_path_is_reconciled_again(tmp_path: Path) -> None:
    path = tmp_path / "kanban.db"
    seen = Reconciled()
    open_board(path, reconciled=seen).close()
    restored = tmp_path / "restored.db"
    with closing(sqlite3.connect(restored)) as conn:
        conn.executescript(OLD_BOARD)
    os.replace(restored, path)  # a backup put back: another file at the same path
    board = open_board(path, reconciled=seen)
    try:
        running = board.task("t1")
        assert running is not None and running.current_run_id is not None
        assert [e.kind for e in board.events("t1")] == ["promoted"]
    finally:
        board.close()


def test_a_board_whose_schema_another_process_changed_is_reconciled_again(tmp_path: Path) -> None:
    path = tmp_path / "kanban.db"
    seen = Reconciled()
    open_board(path, reconciled=seen).close()
    wanted = _indexes(path)
    dropped = sorted(wanted)[0]
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(f"DROP INDEX {dropped}")
    open_board(path, reconciled=seen).close()
    assert _indexes(path) == wanted


def test_an_owner_checks_a_board_once_and_a_plain_open_every_time(tmp_path: Path) -> None:
    """A row an older writer adds after the owner's first open (no schema change) waits for the next plain open,
    as it waits in `main` for the next process; the owner's later opens run no checks."""
    path = tmp_path / "kanban.db"
    seen = Reconciled()
    open_board(path, reconciled=seen).close()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES ('t9', 'ready', NULL, 1)")
    open_board(path, reconciled=seen).close()
    assert _kinds(path) == ["ready"]
    open_board(path).close()
    assert _kinds(path) == ["promoted"]
    other = Reconciled()  # another owner (another process) checks for itself
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES ('t9', 'ready', NULL, 2)")
    open_board(path, reconciled=other).close()
    assert _kinds(path) == ["promoted", "promoted"]


def test_a_board_deleted_under_the_owner_is_created_again(tmp_path: Path) -> None:
    """`main` fa72a1edf8 (#83445): a path the process had initialized lost its file, and the next open handed back
    an empty database with no tables. Here an empty file is created on `main`'s schema whatever the owner saw."""
    path = tmp_path / "kanban.db"
    seen = Reconciled()
    open_board(path, reconciled=seen).close()
    path.unlink()
    board = open_board(path, reconciled=seen)
    try:
        assert board.tasks() == []
    finally:
        board.close()
    with closing(sqlite3.connect(path)) as conn:
        assert "tasks" in {name for (name,) in conn.execute("SELECT name FROM sqlite_master")}


def test_the_rpc_server_checks_a_board_once_and_a_restored_board_again(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The desktop polls its board every few seconds (`kanban.events`) and reads it (`kanban.board`): the server
    holds one `Reconciled`, so a poll of a board it already opened up to date runs no checks (the row an older
    writer added waits, as for the gateway's notifier), and a board put back at the same path is checked again."""
    for key in ("HOME", "USERPROFILE", "HERMES_HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    app = assembly.start(Home.at(tmp_path))
    call = Call(Connection(send=lambda _: None), app.services)
    try:
        boards = Boards.at(app.services.home.root, config_files.environ())
        slug = boards.resolve(None)
        path = boards.database(slug, explicit=True)
        open_board(path).close()
        kanban.events(call, kt.BoardPoll(board=slug))
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES ('t9', 'ready', NULL, 1)")
        kanban.events(call, kt.BoardPoll(board=slug))
        kanban.board(call, m.GetBoard(board=slug))
        assert _kinds(path) == ["ready"]
        restored = tmp_path / "restored.db"
        with closing(sqlite3.connect(restored)) as conn:
            conn.executescript(OLD_BOARD)
        os.replace(restored, path)
        shown = kanban.board(call, m.GetBoard(board=slug))
        assert {card.id for card in shown.tasks} >= {"t1"}
        assert _kinds(path)[0] == "promoted"
    finally:
        app.close()
