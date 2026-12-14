"""A person's Stop holds a session's queued inputs, and the hold outlives the process (harness invariant 33).

The hold is a `state_meta` row (`hermes.store.admissions.Admissions.hold`): the inputs stay `queued`, the next
process reads `held()` and starts none of them until new input or a resume lifts it (`release`); a hold whose rows
all left the queue holds nothing, and nothing is held when nothing was queued. `main` keeps the hold in memory
(gateway/session_queue_hold.py: its restart lets the queue run); it opens, lists and continues a home that carries
the row, and leaves the row as it found it. A turn lost with its process stays `unknown` (main's own status), and
a Retry links its new request to it in the payload (harness invariant 34), which main reads past.
"""

import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_cli_repl_vs_main import stop_daemons

from hermes.store.admissions import Admissions, Intent
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

SESSION = "20261214_090000_abcdef"


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    db = open_state(home)
    try:
        SessionStore(db).create(
            SessionRecord(id=SESSION, source="desktop", model="m", started_at=1.0, cwd="/", profile_name="default",
                          user_id=None, system_prompt="p", tool_surface="[]", billing_provider="custom",
                          billing_base_url="http://127.0.0.1:9/v1"),
            MessageRecord(role="user", content="first", timestamp=time.time(), uid="r-0"))
    finally:
        db.close()
    return home


def _queue(home: Path, *requests: str) -> None:
    db = open_state(home)
    try:
        for request in requests:
            Admissions(db).queue(SESSION, request, Intent.QUEUE, {"text": request})
    finally:
        db.close()


def _hold_row(home: Path) -> tuple | None:
    with closing(sqlite3.connect(home / "state.db")) as conn:
        return conn.execute("SELECT value FROM state_meta WHERE key = ?",
                            ("hermes.queue_hold.v1:" + SESSION,)).fetchone()


def _admissions(home: Path) -> Admissions:
    """The ledger as a new process opens it."""
    return Admissions(open_state(home))


def test_nothing_queued_holds_nothing(tmp_path: Path) -> None:
    home = _home(tmp_path)
    ledger = _admissions(home)
    try:
        assert ledger.hold(SESSION) is False
        assert ledger.held() == frozenset()
    finally:
        ledger.db.close()


def test_a_hold_outlives_the_process_and_keeps_the_queue_in_order(tmp_path: Path) -> None:
    home = _home(tmp_path)
    _queue(home, "r-1", "r-2")
    ledger = _admissions(home)
    try:
        assert ledger.hold(SESSION) is True
    finally:
        ledger.db.close()
    later = _admissions(home)
    try:
        assert later.held() == {SESSION}
        assert [a.request for a in later.queued()] == ["r-1", "r-2"]  # still queued, oldest first
        assert later.release(SESSION) is True
        assert later.held() == frozenset()
        assert later.release(SESSION) is False
    finally:
        later.db.close()


def test_a_hold_whose_rows_left_the_queue_holds_nothing(tmp_path: Path) -> None:
    home = _home(tmp_path)
    _queue(home, "r-1")
    ledger = _admissions(home)
    try:
        assert ledger.hold(SESSION)
        (only,) = ledger.queued()
        ledger.finish(only.id, "discarded")
        assert ledger.held() == frozenset()
    finally:
        ledger.db.close()


def test_input_queued_after_the_stop_never_revives_a_spent_hold(tmp_path: Path) -> None:
    """The hold names what was queued at the Stop. Once that left the queue, a later input runs after a restart."""
    home = _home(tmp_path)
    _queue(home, "r-1")
    ledger = _admissions(home)
    try:
        assert ledger.hold(SESSION)
        (only,) = ledger.queued()
        ledger.finish(only.id, "answered")
    finally:
        ledger.db.close()
    _queue(home, "r-2")
    later = _admissions(home)
    try:
        assert later.held() == frozenset()
    finally:
        later.db.close()


def test_input_queued_behind_a_hold_waits_with_it(tmp_path: Path) -> None:
    home = _home(tmp_path)
    _queue(home, "r-1")
    ledger = _admissions(home)
    try:
        assert ledger.hold(SESSION)
    finally:
        ledger.db.close()
    _queue(home, "r-2")
    later = _admissions(home)
    try:
        assert later.held() == {SESSION}
        assert [a.request for a in later.queued()] == ["r-1", "r-2"]
    finally:
        later.db.close()


def test_deleting_the_session_drops_its_hold(tmp_path: Path) -> None:
    home = _home(tmp_path)
    _queue(home, "r-1")
    db = open_state(home)
    try:
        ledger = Admissions(db)
        assert ledger.hold(SESSION)
        (only,) = ledger.queued()
        ledger.finish(only.id, "answered")
        store = SessionStore(db)
        assert store.delete(SESSION, time.time(), expected=store.deletion_scope(SESSION))
    finally:
        db.close()
    with closing(sqlite3.connect(home / "state.db")) as conn:
        held = conn.execute("SELECT COUNT(*) FROM state_meta WHERE key GLOB 'hermes.queue_hold.v1:*'").fetchone()
    assert held == (0,)


def test_a_retry_names_the_lost_request_it_runs_again(tmp_path: Path) -> None:
    """A turn lost with its process is `unknown`; a person's Retry admits a new request linked to it (harness
    invariant 34), in the payload so the table keeps `main`'s columns."""
    home = _home(tmp_path)
    ledger = _admissions(home)
    try:
        ledger.begin(SESSION, "r-lost", Intent.QUEUE, {"text": "slow one"}, epoch=1, generation=1)
        assert ledger.abandon_started(epoch=2) == 1
        (lost,) = ledger.unknown(SESSION)
        assert lost.request == "r-lost" and lost.retry_of is None
        ledger.queue(SESSION, "r-retry", Intent.QUEUE, {"text": "slow one", "retry_of": "r-lost"})
        assert ledger.find(SESSION, "r-retry").retry_of == "r-lost"
    finally:
        ledger.db.close()


@requires_main
def test_main_opens_lists_and_keeps_a_home_with_a_held_queue(tmp_path: Path) -> None:
    """`main` opens, lists and exports a home holding a held queue, a lost turn and its retry, and leaves them."""
    home = _home(tmp_path)
    _queue(home, "r-1")
    ledger = _admissions(home)
    try:
        ledger.begin(SESSION, "r-lost", Intent.QUEUE, {"text": "slow one"}, epoch=1, generation=1)
        ledger.abandon_started(epoch=2)
        ledger.queue(SESSION, "r-retry", Intent.QUEUE, {"text": "slow one", "retry_of": "r-lost"})
        assert ledger.hold(SESSION)
    finally:
        ledger.db.close()
    before = _hold_row(home)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "user"), "TZ": "UTC", "NO_COLOR": "1", "TERM": "dumb",
           "HERMES_NO_UPDATE_CHECK": "1", "BENCH_HOME": str(home), "BENCH_CWD": str(tmp_path)}
    try:
        for argv in (["sessions", "list"], ["sessions", "stats"], ["sessions", "export", "-", "--session-id", SESSION]):
            done = subprocess.run([str(launcher()), str(main_hermes()), *argv], capture_output=True, text=True,
                                  env=env, cwd=tmp_path, stdin=subprocess.DEVNULL, timeout=300)
            assert done.returncode == 0, (argv, done.stdout, done.stderr)
            assert "Traceback" not in done.stderr, argv
    finally:
        stop_daemons(home)
    assert before is not None and _hold_row(home) == before
    later = _admissions(home)
    try:
        assert later.held() == {SESSION}
        assert [a.request for a in later.unknown(SESSION)] == ["r-lost"]
        assert later.find(SESSION, "r-retry").retry_of == "r-lost"
    finally:
        later.db.close()
