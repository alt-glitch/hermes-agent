"""`state.db` holds every conversation, so it and its `-wal`/`-shm` are the owner's alone, whatever the umask.

`main` made them owner-only in 1916cb249d (SQLite otherwise creates them by the umask, 0644 under 0022) and
tightens an existing 0644 file on the next writable open, without reopening it (a close would drop a live
connection's POSIX locks). A `state.db` link is followed only when it is the operator's own link to a store of
their own (`main` #145075; the store it names is tightened too, as `main`'s registry resolves the name first); a
dangling link or a linked sidecar is refused before SQLite follows it (#109857), so the store is never created or
written wherever a link points, and the refusal is an ordinary open error (a plain line from `hermes sessions`).

Driven through the store's own entry point, `hermes.store.open_state`, on real files.
"""

import os
import sqlite3
import stat
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from hermes.store import open_state
from hermes.store.db import UnsafeLink

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")


@pytest.fixture(autouse=True)
def umask_0022() -> Iterator[None]:
    before = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(before)


def mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def files(home: Path) -> dict[str, int]:
    return {p.name: mode(p) for p in home.iterdir() if p.name.startswith("state.db")}


def test_a_new_store_and_its_sidecars_are_owner_only(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(lambda conn: conn.execute("INSERT INTO sessions(id, source, started_at) VALUES ('s', 'cli', 1)"))
        seen = files(tmp_path)
    assert seen.keys() >= {"state.db", "state.db-wal", "state.db-shm"}
    assert set(seen.values()) == {0o600}, seen


def test_an_existing_readable_store_is_tightened_on_the_next_open(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)):
        pass
    db_file = tmp_path / "state.db"
    db_file.chmod(0o644)
    with closing(sqlite3.connect(db_file)) as other:  # another process's live connection, sidecars 0644
        other.execute("PRAGMA journal_mode=wal")
        other.execute("INSERT INTO sessions(id, source, started_at) VALUES ('a', 'cli', 1)")
        other.commit()
        for sidecar in ("state.db-wal", "state.db-shm"):
            (tmp_path / sidecar).chmod(0o644)
        with closing(open_state(tmp_path)) as db:
            assert set(files(tmp_path).values()) == {0o600}, files(tmp_path)
            # the other connection kept its locks: it still writes, and this one reads what it wrote
            other.execute("INSERT INTO sessions(id, source, started_at) VALUES ('b', 'cli', 2)")
            other.commit()
            assert db.read(lambda conn: conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]) == 2


def test_the_operators_own_link_to_a_store_elsewhere_is_followed_and_tightened(tmp_path: Path) -> None:
    elsewhere = tmp_path / "big-disk"
    elsewhere.mkdir()
    with closing(open_state(elsewhere)):
        pass
    target = elsewhere / "state.db"
    target.chmod(0o640)
    home = tmp_path / "home"
    home.mkdir()
    (home / "state.db").symlink_to(target)
    with closing(open_state(home)) as db:
        db.write(lambda conn: conn.execute("INSERT INTO sessions(id, source, started_at) VALUES ('s', 'cli', 1)"))
    assert (home / "state.db").is_symlink() and mode(target) == 0o600
    with closing(sqlite3.connect(target)) as conn:
        assert conn.execute("SELECT id FROM sessions").fetchall() == [("s",)]


def test_a_dangling_link_is_refused_and_nothing_is_created_where_it_points(tmp_path: Path) -> None:
    mount = tmp_path / "unmounted-volume"
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "state.db").symlink_to(mount / "state.db")
    mount.mkdir()  # the mount point is there, the volume is not
    with pytest.raises(UnsafeLink):
        open_state(tmp_path / "home")
    assert list(mount.iterdir()) == []


@pytest.mark.parametrize("sidecar", ["state.db-wal", "state.db-shm"])
def test_a_linked_sidecar_is_refused_before_sqlite_follows_it(tmp_path: Path, sidecar: str) -> None:
    with closing(open_state(tmp_path)):
        pass
    victim = tmp_path / "victim"
    victim.write_bytes(b"not yours")
    victim.chmod(0o644)
    (tmp_path / sidecar).symlink_to(victim)
    with pytest.raises(UnsafeLink):
        open_state(tmp_path)
    assert victim.read_bytes() == b"not yours" and mode(victim) == 0o644


def test_a_refused_link_reads_as_one_plain_line_from_the_cli(tmp_path: Path) -> None:
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "state.db").symlink_to(tmp_path / "gone" / "state.db")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / "home")}
    done = subprocess.run([sys.executable, "-m", "hermes.cli", "sessions", "delete", "abc", "--yes"], env=env,
                          capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert done.returncode == 1 and "Traceback" not in done.stderr + done.stdout
    assert "Could not open your session history database." in done.stdout
    assert "symbolic link Hermes does not follow" in done.stdout
    assert not (tmp_path / "gone").exists()
