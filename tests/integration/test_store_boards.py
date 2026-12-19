"""`kanban.db` and `projects.db` through `hermes.store`: real files, real SQLite.

- A fresh file is `main`'s schema byte for byte (`contracts/db/kanban.db.sql`, `projects.db.sql`).
- An old board (a `tasks` table of `main`'s first shape with a running task holding its claim on
  the row, text ids, a text notification cursor, legacy event kinds and a park with a marker) opens:
  columns land in `main`'s order, the running task gets its run row, the tables with text ids are
  rebuilt, kinds are renamed, the park's deadline is armed; a second open writes nothing.
- The park marker grammar: a stated time is never cut down to its date.
"""

import datetime
import sqlite3
from pathlib import Path

import pytest

from hermes.store.kanban import open_board, park_deadline
from hermes.store.projects import open_projects

REPO = Path(__file__).resolve().parents[2]


def golden(name: str) -> list[tuple[str, str]]:
    found: list[list[str]] = []
    for line in (REPO / "contracts" / "db" / name).read_text(encoding="utf-8").splitlines():
        if line.startswith("-- index ") or line.startswith("-- table "):
            found.append([line.split()[2], ""])
        elif not line.startswith("--") and found:
            found[-1][1] += ("\n" if found[-1][1] else "") + line
    return sorted((n, sql.rstrip(";")) for n, sql in found)


def schema(path: Path) -> list[tuple[str, str]]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return sorted(conn.execute("SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall())
    finally:
        conn.close()


def test_fresh_files_are_mains_schemas(tmp_path: Path) -> None:
    open_board(tmp_path / "kanban.db").close()
    open_projects(tmp_path).close()
    assert schema(tmp_path / "kanban.db") == golden("kanban.db.sql")
    assert schema(tmp_path / "projects.db") == golden("projects.db.sql")


OLD_BOARD = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL, created_at INTEGER NOT NULL,
  spawn_failures INTEGER, last_spawn_error TEXT, claim_lock TEXT, claim_expires INTEGER, worker_pid INTEGER,
  started_at INTEGER);
CREATE TABLE task_events (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT,
  created_at INTEGER NOT NULL);
CREATE TABLE task_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, profile TEXT, step_key TEXT,
  status TEXT NOT NULL, claim_lock TEXT, claim_expires INTEGER, worker_pid INTEGER, max_runtime_seconds INTEGER,
  last_heartbeat_at INTEGER, started_at INTEGER NOT NULL, ended_at INTEGER, outcome TEXT, summary TEXT,
  metadata TEXT, error TEXT);
CREATE TABLE kanban_notify_subs (task_id TEXT NOT NULL, platform TEXT NOT NULL, chat_id TEXT NOT NULL,
  thread_id TEXT NOT NULL DEFAULT '', user_id TEXT, created_at INTEGER NOT NULL, last_event_id TEXT,
  PRIMARY KEY (task_id, platform, chat_id, thread_id));
INSERT INTO tasks VALUES ('t1', 'Write the report', 'running', 100, 2, 'boom', 'host:1', 999, 4242, 150);
INSERT INTO tasks VALUES ('t2', 'Wait for Monday', 'scheduled', 101, NULL, NULL, NULL, NULL, NULL, NULL);
INSERT INTO task_events VALUES ('e-1', 't1', 'ready', NULL, 100);
INSERT INTO task_events VALUES ('e-2', 't2', 'scheduled',
  '{"reason": "SCHEDULED_UNTIL=2027-01-04T09:00:00Z - after the holidays"}', 101);
INSERT INTO kanban_notify_subs VALUES ('t1', 'telegram', '42', '', 'u', 100, '7');
INSERT INTO kanban_notify_subs VALUES ('t1', 'tui', 'local', '', NULL, 100, 'x');
"""


def test_an_old_board_opens_as_main_upgrades_it(tmp_path: Path) -> None:
    path = tmp_path / "kanban.db"
    conn = sqlite3.connect(path)
    conn.executescript(OLD_BOARD)
    conn.close()
    board = open_board(path)
    try:
        running, parked = board.task("t1"), board.task("t2")
        assert running is not None and parked is not None
        assert (running.consecutive_failures, running.last_failure_error) == (2, "boom")
        assert running.current_run_id is not None
        assert [(r.status, r.claim_lock, r.worker_pid, r.started_at) for r in board.runs("t1")] == [
            ("running", "host:1", 4242, 150)]
        assert [e.kind for e in board.events("t1")] == ["promoted"]
        assert parked.scheduled_until == int(datetime.datetime(2027, 1, 4, 9, tzinfo=datetime.UTC).timestamp())
    finally:
        board.close()
    conn = sqlite3.connect(path)
    subs = conn.execute("SELECT platform, delivery_mode, last_event_id FROM kanban_notify_subs ORDER BY platform")
    assert subs.fetchall() == [("telegram", "notify+wake", 7), ("tui", "notify", 0)]
    assert [r[2] for r in conn.execute("PRAGMA table_info(task_events)") if r[1] == "id"] == ["INTEGER"]
    conn.close()
    before = path.read_bytes()
    open_board(path).close()
    assert path.read_bytes() == before


@pytest.mark.parametrize(("reason", "expected"), [
    ("SCHEDULED_UNTIL=2027-01-04T09:00:00Z", datetime.datetime(2027, 1, 4, 9, tzinfo=datetime.UTC)),
    ("park. SCHEDULED_UNTIL: `2027-01-04T09:00+01:00`, then go", datetime.datetime(2027, 1, 4, 8, tzinfo=datetime.UTC)),
    ("SCHEDULED_UNTIL=2027-01-04", datetime.datetime(2027, 1, 4, tzinfo=datetime.UTC)),
    ("SCHEDULED_UNTIL=2027-01-04 9:20", None),          # a stated time read only to its date
    ("SCHEDULED_UNTIL 2027-01-04", None),               # no separator
    ("SCHEDULED_UNTIL=2027-01-04T09:00:00.1234567Z", None),
    ("no marker", None),
])
def test_the_park_marker_is_read_whole_or_not_at_all(reason: str, expected: datetime.datetime | None) -> None:
    got = park_deadline(reason, datetime.UTC)
    assert got == (None if expected is None else int(expected.timestamp()))


@pytest.mark.parametrize("zone", [datetime.timezone(datetime.timedelta(hours=5)),
                                  datetime.timezone(datetime.timedelta(hours=-7, minutes=-30))])
def test_a_marker_without_an_offset_is_read_in_the_configured_zone(zone: datetime.tzinfo) -> None:
    """`main` 64cedef5fa: a naive `SCHEDULED_UNTIL` means the configured Hermes timezone, not the machine's."""
    expected = datetime.datetime(2027, 1, 4, 9, tzinfo=zone)
    assert park_deadline("SCHEDULED_UNTIL=2027-01-04T09:00", zone) == int(expected.timestamp())
