"""Only deliberate retention policy can delete. Every writer and every startup shares the same clock."""

import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from hermes.core.home import Home
from hermes.core.proc import Lease, acquire
from hermes.store.records import MessageRecord
from hermes.store.sessions import SessionStore, open_state

DAY = 86400
NOW = 1_750_000_000


def seed(path: Path, config: str = "auto_prune: true") -> None:
    (path / "config.yaml").write_text("sessions:\n  " + config + "\n")
    with closing(open_state(path)) as db:
        db.write(lambda c: c.executescript("""
            INSERT INTO sessions (id, source, started_at, ended_at, pinned, archived, title) VALUES
              ('expired-chat','cli',100,200,0,0,'old'),
              ('protected-chat','cli',100,200,1,0,NULL),
              ('archived-chat','cli',100,200,0,1,NULL),
              ('messaging-chat','telegram',100,NULL,0,0,NULL),
              ('interactive-chat','desktop',100,NULL,0,0,NULL),
              ('idle-job','cron',100,NULL,0,0,'draft'),
              ('empty-job','cron',100,NULL,0,0,NULL),
              ('recent-activity','cli',100,200,0,0,NULL);
            INSERT INTO messages (session_id, role, content, timestamp) VALUES
              ('recent-activity','user','recent',1750000000),
              ('expired-chat','user','old',101),
              ('idle-job','user','keep until tomorrow',101);
        """))
    (path / "sessions").mkdir(exist_ok=True)
    for key in ("expired-chat", "idle-job", "empty-job", "messaging-chat"):
        (path / "sessions" / f"{key}.json").write_text("{}")


def run(path: Path, now: float = NOW) -> None:
    from hermes.store.sweep import run_due

    run_due(Home.at(path), {}, now=now)


def states(path: Path) -> dict[str, tuple[float | None, str | None, int, int]]:
    with closing(sqlite3.connect(path / "state.db")) as conn:
        return {key: (end, reason, archived, auto) for key, end, reason, archived, auto in
                conn.execute("SELECT id, ended_at, end_reason, archived, auto_archived FROM sessions")}


@pytest.mark.parametrize("setting", ["", "auto_prune: false", 'auto_prune: "false"', "auto_prune: 2",
                                     "auto_prune: true\n  retention_days: -1", "auto_prune: ["])
def test_undecided_off_or_invalid_never_prunes(tmp_path: Path, setting: str) -> None:
    seed(tmp_path, setting)
    original = states(tmp_path)
    run(tmp_path)
    assert states(tmp_path) == original
    assert len(list((tmp_path / "sessions").iterdir())) == 4


def test_prune_then_reap_gives_stale_work_its_own_complete_window(tmp_path: Path) -> None:
    seed(tmp_path)
    run(tmp_path)
    after = states(tmp_path)
    # As in main, archiving changes visibility. Pinning protects history from automatic removal.
    assert "archived-chat" not in after
    assert set(after) == {"protected-chat", "messaging-chat", "interactive-chat",
                          "idle-job", "recent-activity"}
    assert after["idle-job"][:2] == (NOW, "startup_orphan_reap")
    assert after["messaging-chat"][0] is None and after["interactive-chat"][0] is None
    assert {p.stem for p in (tmp_path / "sessions").iterdir()} == {"idle-job", "messaging-chat"}
    run(tmp_path, NOW + 89 * DAY)
    assert states(tmp_path) == after
    run(tmp_path, NOW + 91 * DAY)
    assert set(states(tmp_path)) == set(after) - {"idle-job", "recent-activity"}


@pytest.mark.parametrize("directory", ["rpc/busy", "state/turns"])
def test_an_active_turn_survives_restart_and_the_sweep_clock_is_shared(tmp_path: Path, directory: str) -> None:
    seed(tmp_path)
    root = tmp_path / directory
    root.mkdir(parents=True)
    lease = acquire(root / hashlib.sha256(b"expired-chat").hexdigest()[:32], timeout=1)
    assert isinstance(lease, Lease)
    try:
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(run, (tmp_path, tmp_path)))
        assert "expired-chat" in states(tmp_path)
        assert "empty-job" not in states(tmp_path)
    finally:
        lease.release()
    run(tmp_path, NOW + DAY - 1)
    assert "expired-chat" in states(tmp_path)
    run(tmp_path, NOW + DAY)
    assert "expired-chat" not in states(tmp_path)


def test_automatic_hiding_is_reversible_while_a_manual_archive_stays_hidden(tmp_path: Path) -> None:
    seed(tmp_path, "auto_archive: true")
    run(tmp_path)
    after = states(tmp_path)
    assert after["expired-chat"][2:] == (1, 1)
    assert after["protected-chat"][2:] == (0, 0)
    assert after["archived-chat"][2:] == (1, 0)
    assert after["recent-activity"][2:] == (0, 0)
    with closing(open_state(tmp_path)) as db:
        for key in ("expired-chat", "archived-chat"):
            SessionStore(db).append(key, MessageRecord("user", "back", NOW + 3))
    assert states(tmp_path)["expired-chat"][2:] == (0, 0)
    assert states(tmp_path)["archived-chat"][2:] == (1, 0)


def test_forked_compression_does_not_hide_current_or_pinned_siblings(tmp_path: Path) -> None:
    seed(tmp_path, "auto_archive: true\n  auto_archive_days: 0.5")
    with closing(open_state(tmp_path)) as db:
        db.write(lambda c: c.executescript("""
            INSERT INTO sessions (id, source, started_at, ended_at, pinned, parent_session_id, end_reason)
            VALUES ('old-root','cli',100,200,0,NULL,'compression'),
                   ('idle-sibling','cli',1749950000,1749950100,0,'old-root','close'),
                   ('recent-sibling','cli',1749999800,1749999900,0,'old-root','close'),
                   ('pinned-sibling','cli',300,400,1,'old-root','close');
        """))
    run(tmp_path)
    after = states(tmp_path)
    assert after["idle-sibling"][2:] == after["old-root"][2:] == (1, 1)
    assert after["recent-sibling"][2:] == after["pinned-sibling"][2:] == (0, 0)


def test_automatic_cleanup_keeps_its_own_policy_when_archiving_is_misconfigured(tmp_path: Path) -> None:
    seed(tmp_path, "auto_archive: true\n  auto_archive_days: broken\n  auto_prune: true")
    run(tmp_path)
    after = states(tmp_path)
    assert "expired-chat" not in after
    assert after["messaging-chat"][2:] == (0, 0)


def test_a_failed_sweep_rolls_back_deletion_receipts_and_throttle_then_retries(tmp_path: Path) -> None:
    seed(tmp_path)
    original = states(tmp_path)
    with closing(open_state(tmp_path)) as db:
        db.write(lambda c: c.execute("""CREATE TRIGGER reject_stamp BEFORE INSERT ON state_meta
            WHEN NEW.key='last_auto_prune' BEGIN SELECT RAISE(ABORT,'disk full'); END"""))
    run(tmp_path)
    assert states(tmp_path) == original
    assert (tmp_path / "sessions/expired-chat.json").is_file()
    with closing(open_state(tmp_path)) as db:
        assert db.read(lambda c: c.execute(
            "SELECT count(*) FROM state_meta WHERE key LIKE '%expired-chat%' OR key='last_auto_prune'"
        ).fetchone()[0]) == 0
        db.write(lambda c: c.execute("DROP TRIGGER reject_stamp"))
    run(tmp_path)
    assert "expired-chat" not in states(tmp_path)


def test_late_maintenance_worker_cannot_prune_a_replacement_profile(tmp_path: Path) -> None:
    from hermes.core.profiles.ownership import ProfileOwner
    from hermes.services.maintenance import main

    home = tmp_path / "primary"
    home.mkdir()
    seed(home)
    owner = ProfileOwner.bind(home)
    assert owner.identity
    args = ["tick", *map(str, owner.identity)]
    home.rename(tmp_path / "former")
    home.mkdir()
    seed(home)
    original = states(home)
    assert main(args, {"HERMES_HOME": str(home)}) == 0
    assert states(home) == original
    assert states(tmp_path / "former") == original
    current = ProfileOwner.bind(home)
    assert current.identity
    assert main(["tick", *map(str, current.identity)], {"HERMES_HOME": str(home)}) == 0
    assert "expired-chat" not in states(home)
    assert states(tmp_path / "former") == original


def test_one_profile_can_disable_deletion_while_a_worker_waits_to_open_the_store(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.store import sweep

    seed(tmp_path)
    before = states(tmp_path)
    read = sweep.choice

    def decide(path, env):
        first = read(path, env)
        (path / "config.yaml").write_text("sessions:\n  auto_prune: false\n")
        return first

    monkeypatch.setattr(sweep, "choice", decide)
    run(tmp_path)
    assert states(tmp_path) == before


@pytest.mark.parametrize("source", ["profile-env", "managed", "retention-days"])
def test_policy_change_before_commit_rolls_back_history_and_schedule(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    from hermes.store import sweep

    seed(tmp_path, "auto_prune: ${PRUNE}")
    env = tmp_path / ".env"
    env.write_text("PRUNE=true\n")
    policy = tmp_path / "managed"
    policy.mkdir()
    managed = policy / "config.yaml"
    settings = {"HERMES_MANAGED_DIR": str(policy)}
    original = states(tmp_path)
    stamp = sweep._stamp
    changed = False

    def revoke(conn: sqlite3.Connection, key: str, now: float) -> None:
        nonlocal changed
        stamp(conn, key, now)
        assert key == "last_auto_prune"
        assert conn.execute("SELECT 1 FROM sessions WHERE id='expired-chat'").fetchone() is None
        if source == "profile-env":
            env.write_text("PRUNE=false\n")
        elif source == "managed":
            managed.write_text("sessions:\n  auto_prune: false\n")
        else:
            managed.write_text("sessions:\n  retention_days: 50000\n")
        changed = True

    with monkeypatch.context() as patch:
        patch.setattr(sweep, "_stamp", revoke)
        result = sweep.run_due(Home.at(tmp_path), settings, now=NOW)
    assert changed
    assert result == sweep.Sweep()
    assert states(tmp_path) == original
    assert (tmp_path / "sessions/expired-chat.json").read_text() == "{}"
    with closing(sqlite3.connect(tmp_path / "state.db")) as db:
        assert db.execute("SELECT value FROM state_meta WHERE key='last_auto_prune'").fetchone() is None
    managed.unlink(missing_ok=True)
    env.write_text("PRUNE=true\n")
    assert "expired-chat" in sweep.run_due(Home.at(tmp_path), settings, now=NOW).deleted


def test_settings_writer_delays_maintenance_without_advancing_the_clock(tmp_path: Path) -> None:
    from hermes.core.fs import FileLock

    seed(tmp_path)
    original = states(tmp_path)
    with ThreadPoolExecutor(1) as pool, FileLock.beside(tmp_path / ".env"):
        pool.submit(run, tmp_path).result(timeout=5)
    assert states(tmp_path) == original
    run(tmp_path)
    assert "expired-chat" not in states(tmp_path)


def test_waiting_maintenance_cannot_delete_from_a_replaced_database(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.store import sweep

    seed(tmp_path)
    before = states(tmp_path)
    replacement = tmp_path / "other"
    replacement.mkdir()
    seed(replacement)

    def replace(path: Path):
        (replacement / "state.db").replace(path / "state.db")
        return open_state(path)

    monkeypatch.setattr(sweep, "open_state", replace)
    assert sweep.run_due(Home.at(tmp_path), {}, now=NOW) == sweep.Sweep()
    assert states(tmp_path) == before
    assert (tmp_path / "sessions/expired-chat.json").is_file()


def test_vacuum_skips_open_holders_and_retries_after_another_prune(tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.store import holders, sweep

    seed(tmp_path)
    def bloat(name: str) -> None:
        with closing(open_state(tmp_path)) as db:
            db.write(lambda c: c.execute(
                "INSERT INTO messages(session_id,role,content,timestamp) VALUES (?,'user',zeroblob(1000000),1)",
                (name,)))

    bloat("expired-chat")
    monkeypatch.setattr(holders, "refusal", lambda *_: "busy")
    first = sweep.run_due(Home.at(tmp_path), {}, now=NOW)
    assert "expired-chat" in first.deleted and not first.vacuumed
    with closing(open_state(tmp_path)) as db:
        db.write(lambda c: c.execute(
            "INSERT INTO sessions(id,source,started_at,ended_at) VALUES ('also-old','cli',1,3)"))
    bloat("also-old")
    monkeypatch.setattr(holders, "refusal", lambda *_: None)
    assert sweep.run_due(Home.at(tmp_path), {}, now=NOW + DAY).vacuumed
    with closing(open_state(tmp_path)) as db:
        assert db.read(lambda c: c.execute("PRAGMA integrity_check").fetchone()[0]) == "ok"
        assert db.read(lambda c: c.execute(
            "SELECT value FROM state_meta WHERE key='last_vacuum'").fetchone()[0]) == str(NOW + DAY)
