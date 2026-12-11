"""Properties of opening a `state.db` an older Hermes wrote (`hermes.store.migrate`, `_state_upgrade`).

SQ-UPG (sqlite-persistence: "a migration applied twice, skipped or interrupted"): for any file
`main` wrote at schema 35, filled with any sessions and messages,

- opening it leaves every row `main` wrote as it was, and derives the overlay's columns exactly as
  the schema's own triggers derive them for the same rows written into a fresh file;
- a second open changes nothing (not a byte of the file);
- an open interrupted after any number of steps, then repeated, ends where an uninterrupted one
  ends (`@example` below: the step that installs the triggers stopped before its backfill);
- two processes opening the file at once upgrade it once (one copy taken, each step recorded once).

Broken variants shown to fail, evidence in `_refs/tmp/core3/broken/`: the engine without the second
look inside the lock (two backups, a duplicate column), the trigger install committed apart from
its backfill (stale lineage after an interruption), a backfill rule that differs from the triggers'.
"""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import shutil
import sqlite3
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.store import _state_upgrade
from hermes.store.db import statements
from hermes.store.migrate import Plan, Step, upgrade
from hermes.store.sessions import open_state

REPO = Path(__file__).resolve().parents[2]
MAIN_35 = (REPO / "contracts" / "db" / "state.db.sql").read_text(encoding="utf-8")
SETTINGS = settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow])

SOURCES = ["cli", "telegram", "subagent", "cron", "tool", "tui"]
END_REASONS = [None, None, "compression", "compression", "session_reset", "user_exit"]
MARKERS = ["_branched_from", "_delegate_from", "_reset_from", "_chat_adopted"]


def main_file(path: Path) -> None:
    """An empty `state.db` exactly as `main` (770108ef16) creates it: its schema text and rows."""
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA journal_mode=wal")
    conn.execute("BEGIN")
    order = ("CREATE TABLE", "CREATE VIRTUAL TABLE", "CREATE VIEW", "CREATE INDEX", "CREATE UNIQUE INDEX",
             "CREATE TRIGGER")
    found = [s for s in statements(MAIN_35) if "(auto)" not in s and not s.startswith("CREATE TABLE '")]
    for statement in sorted(found, key=lambda s: next(i for i, o in enumerate(order) if s.startswith(o + " "))):
        conn.execute(statement)
    conn.execute("INSERT INTO schema_version VALUES (35)")
    conn.executemany("INSERT INTO state_meta VALUES (?, ?)", [
        ("store_instance_id", "x"), ("message_uid_backfill", "1"), ("legacy_refusal_repair", "1"),
        ("fts_storage_version", "3")])
    conn.execute("COMMIT")
    conn.close()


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
    _break_cycles(sessions)
    messages = [{"session_id": f"s{draw(st.integers(0, n - 1))}", "role": draw(st.sampled_from(["user", "assistant", "tool"])),
                 "content": draw(st.text(max_size=12)), "timestamp": draw(st.sampled_from([101.0 + j, 50.0, -1.0, 5e12]))}
                for j in range(draw(st.integers(0, 12)))]
    return sessions, messages


def _break_cycles(sessions: list[dict]) -> None:
    """A ring of parents (a damaged file) has no lineage independent of the order its rows were
    written in, so the triggers and the backfill cannot be compared on it: the ring is cut."""
    parent_of = {row["id"]: row for row in sessions}
    for row in sessions:
        seen, at = set(), row
        while at is not None and at["parent_session_id"] is not None and at["id"] not in seen:
            seen.add(at["id"])
            at = parent_of.get(at["parent_session_id"])
        if at is not None and at["id"] in seen:
            at["parent_session_id"] = None


def fill(path: Path, sessions: list[dict], messages: list[dict]) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("BEGIN")
    for row in sessions:
        conn.execute(f"INSERT INTO sessions ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    for row in messages:
        conn.execute(f"INSERT INTO messages ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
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


def lineage(path: Path) -> tuple[dict, dict]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        roots = dict(conn.execute("SELECT id, lineage_root_id FROM sessions"))
        activity = dict(conn.execute("SELECT id, lineage_activity_at FROM sessions WHERE lineage_root_id = id"))
        return roots, activity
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
@given(histories())
def test_upgrade_keeps_main_rows_and_derives_what_the_triggers_derive(history: tuple[list[dict], list[dict]]) -> None:
    case = scratch()
    try:
        old, fresh = case / "old" / "state.db", case / "fresh"
        old.parent.mkdir()
        main_file(old)
        fill(old, *history)
        before = table_dump(old)
        open_state(old.parent).close()
        after = table_dump(old, skip=("lineage_root_id", "lineage_activity_at"))
        assert without_ledger(after) == before
        open_state(fresh).close()  # the same rows written through the triggers of a fresh file
        fill(fresh / "state.db", *history)
        assert lineage(old) == lineage(fresh / "state.db")
    finally:
        shutil.rmtree(case, ignore_errors=True)


@SETTINGS
@given(histories())
def test_a_second_open_changes_nothing(history: tuple[list[dict], list[dict]]) -> None:
    case = scratch()
    try:
        main_file(case / "state.db")
        fill(case / "state.db", *history)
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


@SETTINGS
@given(histories(), st.integers(0, len(_state_upgrade.plan(Path('state.db')).steps)), st.booleans())
@example(([{"id": "s0", "source": "cli", "created_source": None, "parent_session_id": None,
            "end_reason": "compression", "model_config": None, "started_at": 100.0, "last_activity_at": None},
           {"id": "s1", "source": "cli", "created_source": None, "parent_session_id": "s0", "end_reason": None,
            "model_config": None, "started_at": 101.0, "last_activity_at": None}], []), 1, True)
def test_an_interrupted_upgrade_converges(history: tuple[list[dict], list[dict]], after: int, within: bool) -> None:
    case = scratch()
    try:
        reference, broken = case / "ref" / "state.db", case / "cut" / "state.db"
        for path in (reference, broken):
            path.parent.mkdir()
            main_file(path)
            fill(path, *history)
        open_state(reference.parent).close()
        try:
            upgrade(broken, interrupted(_state_upgrade.plan(broken), after, within), backup_dir=None)
        except Stop:
            pass
        # Between the cut and the next open, `main` writes a session of its own (no overlay triggers run).
        fill(broken, [{"id": "late", "source": "cli", "started_at": 300.0, "parent_session_id": "s0"}], [])
        fill(reference, [{"id": "late", "source": "cli", "started_at": 300.0, "parent_session_id": "s0"}], [])
        open_state(broken.parent).close()
        open_state(reference.parent).close()
        assert lineage(broken) == lineage(reference)
        minted = ("message_uid",)  # a fresh uuid per row, by `main`'s trigger
        assert without_ledger(table_dump(broken, skip=minted)) == without_ledger(table_dump(reference, skip=minted))
    finally:
        shutil.rmtree(case, ignore_errors=True)


def _open_in_child(home: str, ready, go) -> None:
    ready.set()
    go.wait()
    open_state(Path(home)).close()


def test_two_processes_upgrade_once(tmp_path: Path) -> None:
    main_file(tmp_path / "state.db")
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
    assert sorted(k for (k,) in ledger) == ["hermes.upgrade.lineage.columns", "hermes.upgrade.lineage.objects"]


@SETTINGS
@given(histories(), st.lists(st.tuples(st.integers(0, 7), st.integers(0, 7), st.sampled_from(END_REASONS)),
                             min_size=1, max_size=4))
def test_an_overlay_another_program_removed_is_restored_with_current_rows(
        history: tuple[list[dict], list[dict]], moves: list[tuple[int, int, str | None]]) -> None:
    """`main` rebuilding a table or its FTS triggers can drop the overlay's triggers; rows it then
    changes carry a stale lineage, not an empty one. The next open restores the triggers and
    derives every row again."""
    case = scratch()
    try:
        home, fresh = case / "h", case / "f"
        home.mkdir()
        main_file(home / "state.db")
        fill(home / "state.db", *history)
        open_state(home).close()
        open_state(fresh).close()
        fill(fresh / "state.db", *history)
        conn = sqlite3.connect(home / "state.db", isolation_level=None)
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE '%lineage%'"
                                    ).fetchall():
            conn.execute(f"DROP TRIGGER {name}")
        conn.close()
        for path in (home / "state.db", fresh / "state.db"):
            conn = sqlite3.connect(path, isolation_level=None)
            for child, parent, reason in moves:
                conn.execute("UPDATE sessions SET parent_session_id = ? WHERE id = ? AND ? != ?",
                             (f"s{parent}", f"s{child}", child, parent))
                conn.execute("UPDATE sessions SET end_reason = ? WHERE id = ?", (reason, f"s{parent}"))
            conn.close()
        open_state(home).close()
        assert lineage(home / "state.db") == lineage(fresh / "state.db")
    finally:
        shutil.rmtree(case, ignore_errors=True)
