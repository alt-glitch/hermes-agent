"""`main`'s fixes to its store code (state.db upgrade steps, the board, the cron ledger, projects, the profile
rename), replayed on files shaped as `main` left them before each fix: each test is RED with the fix's hunk
undone here (evidence `_refs/tmp/core6/replay/`)."""

import json
import sqlite3
from pathlib import Path

import pytest
from tests.property.test_store_upgrade import main_file

from hermes.core.clock import Instant
from hermes.core.units import EpochSeconds, seconds
from hermes.store.cron import Claimed, Owner, Status, open_executions
from hermes.store.identity import open_existing_state, rekey_profile
from hermes.store.kanban import open_board
from hermes.store.kanban_workflow import ClaimLock
from hermes.store.kanban_writes import BoardWriter
from hermes.store.projects import DuplicatePrimary, FolderPath, NewProject, ProjectSlug, open_projects
from hermes.store.sessions import open_state


def _stamped(path: Path, version: int, sessions: list[dict[str, object]]) -> None:
    """`main`'s schema with the version row set back to *version* and *sessions* in it."""
    main_file(path)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("UPDATE schema_version SET version = ?", (version,))
    for row in sessions:
        row = {"started_at": 1.0, **row}
        conn.execute(f"INSERT INTO sessions ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                     tuple(row.values()))
    conn.close()


def _config(path: Path, session: str) -> dict[str, object]:
    with sqlite3.connect(path) as conn:
        raw = conn.execute("SELECT model_config FROM sessions WHERE id = ?", (session,)).fetchone()[0]
    return json.loads(raw) if raw else {}


def test_v34_adopts_a_handed_off_chat_but_not_a_row_compression_closed(tmp_path: Path) -> None:
    """`main` 10403e9e52: v34 marks a chat handed off onto a markerless subagent row as adopted by it, but not a
    row compression closed with its continuation after it: recovery would reopen that row and clear the
    `end_reason` that links it to its newer segment, cutting the conversation in two."""
    handed = {"source": "telegram", "created_source": "subagent", "handoff_state": "completed"}
    _stamped(tmp_path / "state.db", 33, [
        {"id": "worker", **handed},
        {"id": "closed", **handed, "end_reason": "compression", "ended_at": 2.0},
        {"id": "tip", **handed, "parent_session_id": "closed", "started_at": 3.0},
        {"id": "worker-fork", **handed, "end_reason": "compression", "ended_at": 2.0},
        {"id": "fork", "source": "tool", "created_source": "subagent", "parent_session_id": "worker-fork"},
    ])
    open_state(tmp_path).close()
    path = tmp_path / "state.db"
    assert _config(path, "worker").get("_chat_adopted") is True
    assert "_chat_adopted" not in _config(path, "closed")
    assert _config(path, "tip").get("_chat_adopted") is True      # the live segment is the chat's row now
    assert _config(path, "worker-fork").get("_chat_adopted") is True  # a tool child is no continuation
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT end_reason FROM sessions WHERE id = 'closed'").fetchone() == ("compression",)


def test_a_task_row_an_outside_writer_stamped_with_iso_text_reads_as_epoch_seconds(tmp_path: Path) -> None:
    """`main` 956c8106a3: SQLite lets raw SQL (a worker's shell) store ISO 8601 text in a task's INTEGER
    timestamps; every reader (the done column's sort, `kanban show`) then crashed on a str. The row
    loader reads such a stamp as epoch seconds, and one it cannot read as None."""
    board = tmp_path / "kanban.db"
    open_board(board).close()
    with sqlite3.connect(board) as conn:
        conn.executemany("INSERT INTO tasks (id, title, status, created_at, started_at, completed_at) "
                         "VALUES (?, ?, 'done', ?, ?, ?)",
                         [("t_iso", "iso", "2026-05-10T15:00:00+00:00", "2026-05-10T15:30:00Z", " 1778428800 "),
                          ("t_int", "int", 1778400000, None, 1778400100),
                          ("t_bad", "bad", "yesterday", "", "not a time")])
    store = open_board(board)
    try:
        iso = store.task("t_iso")
        assert iso is not None
        assert (iso.created_at, iso.started_at, iso.completed_at) == (1778425200, 1778427000, 1778428800)
        bad = store.task("t_bad")
        assert bad is not None and (bad.created_at, bad.started_at, bad.completed_at) == (None, None, None)
        assert [t.id for t in store.tasks(order="completed-desc") if t.completed_at] == ["t_iso", "t_int"]
        assert all(isinstance(t.created_at, int | None) for t in store.tasks(status="done"))
    finally:
        store.close()


def test_a_claim_loses_when_the_card_was_reassigned_after_the_dispatcher_gated_it(tmp_path: Path) -> None:
    """`main` 9734ab0970: the dispatcher gates a card's assignee (allowlist, per-profile cap), then claims;
    a reassign in between spawned an unvetted profile. A claim naming the gated assignee loses with no run
    opened once the card is someone else's, and the next claim for the new assignee wins."""
    store = open_board(tmp_path / "kanban.db")
    try:
        writer = BoardWriter(store.db)
        task = writer.create("ship it", EpochSeconds(100), assignee="alice")
        assert writer.assign(task, "mallory", EpochSeconds(101))
        assert writer.claim(task, ClaimLock("host:1"), EpochSeconds(102), expect_assignee="alice") is None
        after = store.task(task)
        assert after is not None and (after.status, after.claim_lock, after.current_run_id) == ("ready", None, None)
        assert store.runs(task) == []
        claim = writer.claim(task, ClaimLock("host:1"), EpochSeconds(103), expect_assignee="mallory")
        assert claim is not None and [r.profile for r in store.runs(task)] == ["mallory"]
    finally:
        store.close()


def test_a_stale_run_is_filed_unknown_only_as_the_reclaimer_saw_it(tmp_path: Path) -> None:
    """`main` 6b0e0a33a9: recovery read a silent run, probed its owner, then filed it `unknown`; a worker
    stamping progress in between was filed wedged and its job could fire twice. Settling (running ->
    unknown) and abandoning (claimed -> missed) act only on the row as the snapshot saw it."""
    ledger = open_executions(tmp_path)
    owner, at = Owner("p-1", 100, 5), Instant(1_800_000_000.0)
    try:
        def lapsed(_held: object, _now: Instant) -> bool:
            return False

        running = ledger.claim("job", None, "scheduler", owner, at, lapsed)
        claimed = ledger.claim("other", None, "scheduler", owner, at, lapsed)
        assert isinstance(running, Claimed) and isinstance(claimed, Claimed)
        assert ledger.start(running.execution.id, at + seconds(1.0))
        silent, waiting = ledger.get(running.execution.id), ledger.get(claimed.execution.id)
        assert silent is not None and waiting is not None
        assert ledger.beat(running.execution.id, at + seconds(60.0))      # the worker speaks after the read
        assert ledger.beat(claimed.execution.id, at + seconds(60.0))
        assert not ledger.settle(silent, "owner silent", at + seconds(61.0))
        assert not ledger.abandon(waiting, "owner silent", at + seconds(61.0))
        assert {(e.id, e.status) for e in ledger.open_rows()} == {
            (running.execution.id, Status.RUNNING), (claimed.execution.id, Status.CLAIMED)}
        fresh = ledger.get(running.execution.id)
        assert fresh is not None and ledger.settle(fresh, "owner silent", at + seconds(900.0))
        settled = ledger.get(running.execution.id)
        assert settled is not None and (settled.status, settled.error) == (Status.UNKNOWN, "owner silent")
    finally:
        ledger.close()


def test_a_second_project_on_the_same_primary_folder_is_refused(tmp_path: Path) -> None:
    """`main` f378a8fb3b: two projects on one repo each seeded a copy of its subtree. Creating a project
    whose primary folder an unarchived project already has is refused, naming that project, inside the
    write; once that project is archived the folder is free."""
    store = open_projects(tmp_path)
    repo = FolderPath(str(tmp_path / "repo"))
    try:
        def new(slug: str, primary: str) -> NewProject:
            return NewProject(name=slug, slug=ProjectSlug(slug), folders=(FolderPath(primary),),
                              primary=FolderPath(primary))

        first = store.create(new("app", repo), now=1)
        with pytest.raises(DuplicatePrimary) as refused:
            store.create(new("app-again", repo), now=2)
        assert refused.value.existing.id == first
        assert [p.slug for p in store.projects(include_archived=True)] == ["app"]
        assert store.set_archived(first, True)
        second = store.create(new("app-again", repo), now=3)
        assert [p.id for p in store.projects()] == [second]
    finally:
        store.close()


def test_a_renamed_profiles_local_chats_keep_their_frozen_config_credentials(tmp_path: Path) -> None:
    """`main` e4af3ddec6: after a profile rename every local chat's frozen `config_secret_ref` still named
    the departed home, so each failed `launch_credentials_unavailable (home)`. In the renamed profile's own
    file the reference stamped by exactly `<profiles>/<old>` moves to the new home; one naming another home
    stays, the fingerprint stays, and a repeat changes nothing."""
    home = tmp_path / "profiles" / "new"
    old_home = str(home.with_name("old"))
    open_state(home).close()
    ref = {"home": old_home, "profile": old_home, "session": "local-a", "fp": "f1"}
    with sqlite3.connect(home / "state.db") as conn:
        for sid, owner in (("local-a", old_home), ("local-b", "/elsewhere")):
            policy = {"config_secret_ref": "profile-config-v1:" + json.dumps(dict(ref, home=owner, profile=owner))}
            conn.execute("INSERT INTO state_meta (key, value) VALUES (?, ?)",
                         (f"gateway.local_policy.v1:{sid}", json.dumps({"route": "agent:old:local", "policy": policy})))

    def refs() -> dict[str, dict[str, object]]:
        with sqlite3.connect(home / "state.db") as conn:
            rows = conn.execute("SELECT key, value FROM state_meta WHERE key GLOB 'gateway.local_policy.v1:*'")
            return {key.split(":")[-1]: json.loads(json.loads(value)["policy"]["config_secret_ref"]
                                                   .removeprefix("profile-config-v1:")) for key, value in rows}

    db = open_existing_state(home)
    assert db is not None
    try:
        rekey_profile(db, "old", "new", home=home)
        moved = refs()
        assert moved["local-a"] == dict(ref, home=str(home), profile=str(home))
        assert moved["local-b"]["home"] == moved["local-b"]["profile"] == "/elsewhere"
        rekey_profile(db, "old", "new", home=home)
        assert refs() == moved
    finally:
        db.close()
