"""Properties of opening a `state.db` an older Hermes wrote (`hermes.store.migrate`, `_state_upgrade`).

SQ-UPG (sqlite-persistence: "a migration applied twice, skipped or interrupted"): for any file
`main` wrote at schema 35, and any file a build carrying the lineage overlay created or upgraded
(stamped 35 or 36), filled with any sessions and messages,

- opening it leaves every row as it was (the overlay's two dead columns included), drops every
  overlay index and trigger, and leaves `main`'s own objects exactly as `main` declares them;
- a second open changes nothing (not a byte of the file);
- an open interrupted after any number of steps, then repeated, ends where an uninterrupted one
  ends, even when `main` wrote between the two opens;
- two processes opening the file at once upgrade it once (one copy taken, each step recorded once);
- an overlay another program already took apart is finished off.

Broken variants shown to fail, evidence in `_refs/tmp/core3/broken/`: the engine without the second
look inside the lock (two backups, a duplicate column), the trigger install committed apart from
its backfill (stale lineage after an interruption), a backfill rule that differs from the triggers'.
The overlay's removal (`_refs/tmp/core4/broken/upgrade-overlay-*.txt`): a drop that stops at the
first object missing.
"""

import contextlib
import hashlib
import json
import multiprocessing
import os
import shutil
import sqlite3
import stat
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.property.lineage_overlay import add_overlay, created_by_previous_build, main_schema

from hermes.store import SchemaMismatch, state_upgrade
from hermes.store.migrate import Plan, Step, backup, upgrade
from hermes.store.sessions import inspect_history, open_state, open_state_reader

SETTINGS = settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow])

SOURCES = ["cli", "telegram", "subagent", "cron", "tool", "tui"]
END_REASONS = [None, None, "compression", "compression", "session_reset", "user_exit"]
MARKERS = ["_branched_from", "_delegate_from", "_reset_from", "_chat_adopted"]
# Which file: `main`'s own, one an overlay build created (stamped 35 or 36), one it upgraded.
KINDS = ["main", "created-35", "created-36", "upgraded-35", "upgraded-36"]
DEAD = ("lineage_root_id", "lineage_activity_at")  # the overlay's columns: kept, read by nobody


@pytest.mark.parametrize("extra", [
    (),
    ("lineage_root_id TEXT",),
    ("lineage_root_id TEXT", "lineage_activity_at TEXT"),
])
def test_an_unknown_schema_36_is_never_downgraded(tmp_path: Path, extra: tuple[str, ...]) -> None:
    path = tmp_path / "state.db"
    main_file(path)
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as conn:
        for column in extra:
            conn.execute(f"ALTER TABLE sessions ADD COLUMN {column}")
        conn.execute("ALTER TABLE sessions ADD COLUMN newer_metadata TEXT")
        conn.execute("UPDATE schema_version SET version = 36")
    before = path.read_bytes()
    with pytest.raises(SchemaMismatch, match="newer Hermes"), inspect_history(tmp_path):
        pytest.fail("an unsupported file was offered to the reader")
    for opener in (open_state_reader, open_state):
        with pytest.raises(SchemaMismatch, match="newer Hermes"):
            db = opener(tmp_path)
            if db is not None:
                db.close()
    assert path.read_bytes() == before
    assert not (tmp_path / "backups").exists()
    assert not (tmp_path / "state.db.upgrade.lock").exists()


def test_rapid_upgrade_retries_keep_each_private_snapshot(tmp_path: Path) -> None:
    path, copies = tmp_path / "history.db", tmp_path / "backups"
    snapshots = []
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.execute("PRAGMA journal_mode=wal")
        conn.execute("CREATE TABLE history(message TEXT)")
        for text in ("first", "second", "third"):
            conn.execute("INSERT INTO history VALUES (?)", (text,))
            snapshot = backup(path, conn, copies, "upgrade")
            assert snapshot is not None
            snapshots.append(snapshot)

    assert len(set(snapshots)) == len(snapshots)
    assert set(copies.iterdir()) == set(snapshots)
    for count, snapshot in enumerate(snapshots, 1):
        if os.name == "posix":
            assert stat.S_IMODE(snapshot.stat().st_mode) & 0o077 == 0
        with contextlib.closing(sqlite3.connect(snapshot)) as reader:
            assert reader.execute("SELECT COUNT(*) FROM history").fetchone() == (count,)


def main_file(path: Path, *, additions: bool = False) -> None:
    """An empty `state.db` exactly as `main` (770108ef16) creates it: its schema text and rows. With *additions*,
    plus the `hermes_*` indexes this build adds to every file it opens (`state_upgrade.ADDITIONS`, the
    "R4 item 4" rule): what an upgraded file must end as."""
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA journal_mode=wal")
    conn.execute("BEGIN")
    for statement in main_schema():
        conn.execute(statement)
    conn.execute("INSERT INTO schema_version VALUES (35)")
    conn.executemany("INSERT INTO state_meta VALUES (?, ?)", [
        ("store_instance_id", "x"), ("message_uid_backfill", "1"), ("legacy_refusal_repair", "1"),
        ("fts_storage_version", "3")])
    if additions:
        state_upgrade.add_indexes(conn)
    conn.execute("COMMIT")
    conn.close()


def make(path: Path, kind: str, history: tuple[list[dict], list[dict]]) -> None:
    """A file of *kind* holding *history* (written through whatever triggers that file has)."""
    if kind.startswith("created"):
        created_by_previous_build(path, stamp=int(kind[-2:]))
        fill(path, *history)
        return
    main_file(path)
    fill(path, *history)
    if kind.startswith("upgraded"):
        add_overlay(path, stamp=int(kind[-2:]))


@st.composite
def histories(draw: st.DrawFn) -> tuple[list[dict], list[dict]]:
    n = draw(st.integers(1, 8))
    sessions = []
    for i in range(n):
        parent = draw(st.one_of(st.none(), st.integers(0, n - 1)))
        config = {m: draw(st.sampled_from([f"s{parent}" if parent is not None else "x", "x", True]))
                  for m in draw(st.lists(st.sampled_from(MARKERS), unique=True, max_size=2))}
        sessions.append({
            "id": f"s{i}", "source": draw(st.sampled_from(SOURCES)),
            "created_source": draw(st.sampled_from([None, *SOURCES])),
            "parent_session_id": None if parent is None or parent == i else f"s{parent}",
            "end_reason": draw(st.sampled_from(END_REASONS)),
            "model_config": json.dumps(config) if config else draw(st.sampled_from([None, "not json"])),
            "started_at": draw(st.sampled_from([100.0 + i, 200.0 - i, -5.0, 9e12])),
            "last_activity_at": draw(st.sampled_from([None, 150.0 + i, 1e13])),
        })
    messages = [{"session_id": f"s{draw(st.integers(0, n - 1))}",
                 "role": draw(st.sampled_from(["user", "assistant", "tool"])), "content": draw(st.text(max_size=12)),
                 "timestamp": draw(st.sampled_from([101.0 + j, 50.0, -1.0, 5e12]))}
                for j in range(draw(st.integers(0, 12)))]
    return sessions, messages


def fill(path: Path, sessions: list[dict], messages: list[dict]) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("BEGIN")
    for table, rows in (("sessions", sessions), ("messages", messages)):
        for row in rows:
            conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                         tuple(row.values()))
    conn.execute("COMMIT")
    conn.close()


def table_dump(path: Path, *, skip: tuple[str, ...] = ()) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        out = {}
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
                                    " AND name NOT LIKE 'messages_fts%' ORDER BY name"):
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info('{name}')") if r[1] not in skip]
            out[name] = conn.execute(f"SELECT {', '.join(cols)} FROM \"{name}\" ORDER BY rowid").fetchall()
        return out
    finally:
        conn.close()


def objects(path: Path) -> dict[tuple[str, str], str | None]:
    """Every index, trigger and view by (kind, name), with its definition."""
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {(kind, name): sql for kind, name, sql in conn.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE type IN ('index', 'trigger', 'view')")}
    finally:
        conn.close()


def without_ledger(dump: dict[str, list[tuple]]) -> dict[str, list[tuple]]:
    return dump | {"state_meta": [r for r in dump["state_meta"] if not str(r[0]).startswith("hermes.upgrade.")]}


def file_bytes(path: Path) -> str:
    digest = hashlib.sha256()
    for part in (path, Path(f"{path}-wal")):
        if part.exists():
            digest.update(part.read_bytes())
    return digest.hexdigest()


def scratch() -> Path:
    return Path(tempfile.mkdtemp(prefix="upg-"))


@SETTINGS
@given(histories(), st.sampled_from(KINDS))
def test_an_open_keeps_every_row_and_leaves_main_s_schema(history: tuple[list[dict], list[dict]], kind: str) -> None:
    case = scratch()
    try:
        path, reference = case / "h" / "state.db", case / "main" / "state.db"
        for at in (path, reference):
            at.parent.mkdir()
        make(path, kind, history)
        main_file(reference, additions=True)
        before = table_dump(path)
        open_state(path.parent).close()
        after = without_ledger(table_dump(path))
        assert after.pop("schema_version") == [(35,)]
        before.pop("schema_version")
        assert after == before
        assert objects(path) == objects(reference)
    finally:
        shutil.rmtree(case, ignore_errors=True)


@SETTINGS
@given(histories(), st.sampled_from(KINDS[1:]))
def test_a_second_open_changes_nothing(history: tuple[list[dict], list[dict]], kind: str) -> None:
    case = scratch()
    try:
        make(case / "state.db", kind, history)
        first = open_state(case)
        assert first.upgraded is not None
        first.close()
        stamp = file_bytes(case / "state.db")
        again = open_state(case)
        assert again.upgraded is None
        again.close()
        assert file_bytes(case / "state.db") == stamp
        assert len(list((case / "backups" / "state").iterdir())) == 1
    finally:
        shutil.rmtree(case, ignore_errors=True)


class Stop(Exception):
    pass


def interrupted(plan: Plan, after: int, within: bool) -> Plan:
    """*plan* whose run stops once *after* steps have run: before the next one starts, or (*within*)
    at the end of the next one, before its transaction commits, after all its statements ran."""
    done = {"n": 0}

    def cut(step: Step) -> Step:
        def apply(conn: sqlite3.Connection) -> None:
            if done["n"] == after:
                if within:
                    step.apply(conn)
                raise Stop
            step.apply(conn)
            done["n"] += 1
        return Step(step.name, step.needed, apply, step.chunked)

    return Plan([cut(s) for s in plan.steps], plan.version, plan.newest, plan.ledger)


LATE = [{"id": "late", "source": "cli", "started_at": 300.0, "parent_session_id": "s0"}]


@SETTINGS
@given(histories(), st.sampled_from(KINDS[1:]), st.integers(0, len(state_upgrade.plan(Path("state.db")).steps)),
       st.booleans())
@example(([{"id": "s0", "source": "cli", "created_source": None, "parent_session_id": None,
            "end_reason": "compression", "model_config": None, "started_at": 100.0, "last_activity_at": None},
           {"id": "s1", "source": "cli", "created_source": None, "parent_session_id": "s0", "end_reason": None,
            "model_config": None, "started_at": 101.0, "last_activity_at": None}], []), "created-36", 0, True)
def test_an_interrupted_upgrade_converges(history: tuple[list[dict], list[dict]], kind: str, after: int,
                                          within: bool) -> None:
    case = scratch()
    try:
        reference, broken = case / "ref" / "state.db", case / "cut" / "state.db"
        for path in (reference, broken):
            path.parent.mkdir()
            make(path, kind, history)
        open_state(reference.parent).close()
        with contextlib.suppress(Stop):
            upgrade(broken, interrupted(state_upgrade.plan(broken), after, within), backup_dir=None)
        # Between the cut and the next open, `main` writes a session of its own. Where the overlay's
        # triggers are still in the file they fill its dead columns for that row: those may differ.
        fill(broken, LATE, [])
        fill(reference, LATE, [])
        open_state(broken.parent).close()
        open_state(reference.parent).close()
        skip = ("message_uid", *DEAD)  # uids: a fresh uuid per row, by `main`'s trigger
        assert without_ledger(table_dump(broken, skip=skip)) == without_ledger(table_dump(reference, skip=skip))
        assert objects(broken) == objects(reference)
    finally:
        shutil.rmtree(case, ignore_errors=True)


def _open_in_child(home: str, ready, go) -> None:
    ready.set()
    go.wait()
    open_state(Path(home)).close()


def test_two_processes_upgrade_once(tmp_path: Path) -> None:
    created_by_previous_build(tmp_path / "state.db", stamp=36)
    fill(tmp_path / "state.db", [{"id": f"s{i}", "source": "cli", "started_at": float(i)} for i in range(200)], [])
    context = multiprocessing.get_context("spawn")
    go = context.Event()
    children = []
    for _ in range(2):
        ready = context.Event()
        child = context.Process(target=_open_in_child, args=(str(tmp_path), ready, go))
        child.start()
        ready.wait()
        children.append(child)
    go.set()
    for child in children:
        child.join(60)
        assert child.exitcode == 0
    assert len(list((tmp_path / "backups" / "state").iterdir())) == 1
    conn = sqlite3.connect(tmp_path / "state.db")
    ledger = conn.execute("SELECT key FROM state_meta WHERE key LIKE 'hermes.upgrade.%'").fetchall()
    conn.close()
    assert sorted(k for (k,) in ledger) == ["hermes.upgrade.hermes.indexes", "hermes.upgrade.overlay.drop",
                                            "hermes.upgrade.stamp.36-is-35"]


@SETTINGS
@given(histories(), st.sampled_from(KINDS[1:]),
       st.sets(st.sampled_from(state_upgrade.OVERLAY_OBJECTS), min_size=1))
def test_an_overlay_another_program_took_apart_is_finished_off(
        history: tuple[list[dict], list[dict]], kind: str, gone: set[tuple[str, str]]) -> None:
    """`main` rebuilding a table or its full-text triggers drops some of the overlay's objects and
    leaves the rest; the next open removes what is left, whatever it is."""
    case = scratch()
    try:
        home, reference = case / "h", case / "main"
        home.mkdir()
        reference.mkdir()
        make(home / "state.db", kind, history)
        main_file(reference / "state.db", additions=True)
        conn = sqlite3.connect(home / "state.db", isolation_level=None)
        for what, name in gone:
            conn.execute(f"DROP {what.upper()} IF EXISTS {name}")
        conn.close()
        before = table_dump(home / "state.db")
        before.pop("schema_version")  # a file stamped 36 is restamped 35: the rows are what must not move
        open_state(home).close()
        assert objects(home / "state.db") == objects(reference / "state.db")
        after = without_ledger(table_dump(home / "state.db"))
        after.pop("schema_version")
        assert after == before
    finally:
        shutil.rmtree(case, ignore_errors=True)


def _tables_of(statements: tuple[str, ...]) -> dict[str, str]:
    return {s.split()[2]: s for s in statements if s.startswith("CREATE TABLE ") and "VIRTUAL" not in s}


@settings(max_examples=40, deadline=None)
@given(st.integers(1, 35), st.sets(st.sampled_from(sorted(_tables_of(main_schema())))), st.booleans())
@example(30, set(), False)  # `profile rename` on a bare schema-30 file: KeyError 'sqlite_sequence' (cli, run 4)
def test_a_sparse_older_file_opens_with_every_table_of_main(stamp: int, tables: set[str], reader: bool) -> None:
    """A file holding only some of `main`'s tables (or none, beside its version row) opens, by the
    writer and by the reader alike, and ends with every table `main` declares: SQLite's own
    `sqlite_sequence` is SQLite's to make, never a table the upgrade creates."""
    case = scratch()
    try:
        path = case / "state.db"
        conn = sqlite3.connect(path)
        for name in sorted(tables - {"schema_version"}):
            conn.execute(_tables_of(main_schema())[name])
        conn.executescript(f"CREATE TABLE IF NOT EXISTS schema_version (version INTEGER);"
                           f" DELETE FROM schema_version; INSERT INTO schema_version VALUES ({stamp});")
        conn.close()
        if reader:
            db = open_state_reader(case)
            assert db is not None
        else:
            db = open_state(case)
        db.close()
        conn = sqlite3.connect(path)
        try:
            present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            assert conn.execute("SELECT version FROM schema_version").fetchall() == [(35,)]
        finally:
            conn.close()
        assert set(_tables_of(main_schema())) <= present
    finally:
        shutil.rmtree(case, ignore_errors=True)
