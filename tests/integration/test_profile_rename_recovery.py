"""A real writer process exits midway through an agent rename, releasing every SQLite lock."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from hermes.core import liveness, proc
from hermes.core.home import Home, ProfileId, ProfileState
from hermes.rpc import assembly, methods
from hermes.rpc.handlers import profiles
from hermes.rpc.server import Call, Connection, Fail
from hermes.store.db import Database
from hermes.store.sessions import open_state

_CRASH = """
import os, sys
from hermes.core.home import Home, ProfileStore
from hermes.rpc import assembly, methods
from hermes.rpc.handlers import profiles
from hermes.rpc.server import Call, Connection
from hermes.store.db import Database

root = Home.at(sys.argv[1])
stage = sys.argv[2]
app = assembly.start(root)
publish = ProfileStore._publish
write = Database.write

def move(store, source, target, profile):
    if stage == "before":
        os._exit(33)
    publish(store, source, target, profile)
    if stage == "directory":
        os._exit(33)

def commit(database, change):
    result = write(database, change)
    if stage == ("root" if database == app.services.state else "peer"):
        os._exit(33)
    return result

ProfileStore._publish = move
Database.write = commit
call = Call(Connection(send=lambda _: None), app.services)
profiles.profiles_rename(call, methods.RenameProfile(name="work", to="report"))
"""


def _routes(database: Database) -> list[str]:
    return database.read(lambda conn: [row[0] for row in conn.execute("SELECT session_key FROM gateway_routing")])


def _seed(root: Home) -> None:
    old = ProfileId.parse("work")
    peer = root.store.create(old, lambda path: (path / "config.yaml").touch())
    root.store.write_sticky(old)
    with closing(open_state(peer.path)) as history:
        history.write(lambda db: db.execute("INSERT INTO sessions(id, source, session_key, profile_name, started_at) "
                                            "VALUES ('chat', 'loopback', 'agent:work:room', 'work', 1)"))
    with closing(open_state(root.path)) as state:
        state.write(lambda db: db.execute("INSERT INTO gateway_routing VALUES ('', 'agent:work:room', '{}', 1)"))


def _interrupt(root: Home, stage: str) -> Home:
    _seed(root)
    child = subprocess.run([sys.executable, "-c", _CRASH, str(root.path), stage], timeout=15, check=False)
    assert child.returncode == 33
    return root.store.home(ProfileId.parse("work" if stage == "before" else "report"))


@pytest.mark.parametrize("stage", ["before", "directory", "peer", "root"])
def test_restart_keeps_original_or_completes_the_move_without_a_split_route(tmp_path: Path, stage: str) -> None:
    root = Home.at(tmp_path)
    peer = _interrupt(root, stage)
    name = peer.profile.name
    key = f"agent:{name}:room"
    assert liveness.claim_gateway(peer, timeout=0) is None
    for _ in range(2):
        with closing(assembly.start(root)) as app:
            assert root.store.state(peer.profile) is ProfileState.LIVE
            assert root.store.read_sticky() == name
            assert _routes(app.services.state) == [key]
            with closing(sqlite3.connect(peer.path / "state.db")) as db:
                rows = db.execute("SELECT id, session_key, profile_name FROM sessions").fetchall()
                assert rows == [("chat", key, name)]
            lease = liveness.claim_gateway(peer, timeout=0)
            assert isinstance(lease, proc.Lease)
            lease.release()


def test_recovery_leaves_a_replaced_directory_alone_until_the_original_returns(tmp_path: Path) -> None:
    root = Home.at(tmp_path)
    peer = _interrupt(root, "directory")
    saved = tmp_path / "saved"
    peer.path.rename(saved)
    peer.path.mkdir()
    (peer.path / "config.yaml").write_bytes(b"# different owner")
    with closing(assembly.start(root)) as app:
        assert _routes(app.services.state) == ["agent:work:room"]
        assert liveness.claim_gateway(peer, timeout=0) is None
        assert list(peer.path.glob("state.db*")) == []
        assert (peer.path / "config.yaml").read_bytes() == b"# different owner"
    peer.path.rename(tmp_path / "replacement")
    saved.rename(peer.path)
    with closing(assembly.start(root)) as app:
        assert _routes(app.services.state) == ["agent:report:room"]
        assert not liveness.changing(peer)


def test_commit_refusal_releases_the_routes_and_leaves_a_repairable_move(tmp_path: Path) -> None:
    root = Home.at(tmp_path)
    _seed(root)
    target = root.store.home(ProfileId.parse("report"))
    with closing(assembly.start(root)) as app:
        state = app.services.state
        state.write(lambda db: db.execute("CREATE TABLE parent(id INTEGER PRIMARY KEY)"))
        state.write(lambda db: db.execute("CREATE TABLE child(id INTEGER REFERENCES parent(id) "
                                          "DEFERRABLE INITIALLY DEFERRED)"))
        state.write(lambda db: db.execute("CREATE TRIGGER refuse AFTER UPDATE ON gateway_routing "
                                          "BEGIN INSERT INTO child VALUES (0); END"))
        call = Call(Connection(send=lambda _: None), app.services)
        with pytest.raises(Fail, match="FOREIGN KEY"):
            profiles.profiles_rename(call, methods.RenameProfile(name="work", to="report"))
        assert not state.read(lambda db: db.in_transaction)
        assert _routes(state) == ["agent:work:room"]
        assert liveness.claim_gateway(target, timeout=0) is None
        state.write(lambda db: db.execute("DROP TRIGGER refuse"))
    with closing(assembly.start(root)) as app:
        assert _routes(app.services.state) == ["agent:report:room"]
        assert not liveness.changing(target)


@pytest.mark.parametrize("record", [
    "{}",
    '{"old":" Work ","new":"report","device":1,"inode":2}',
    '{"old":"work","new":"default","device":1,"inode":2}',
    '{"old":"root","new":"report","device":1,"inode":2}',
    '{"old":"work","new":"report","device":false,"inode":2}',
])
def test_invalid_rename_authority_does_not_release_either_name(tmp_path: Path, record: str) -> None:
    root = Home.at(tmp_path)
    _seed(root)
    pending = liveness.rename_record(root)
    pending.write_text(record)
    with closing(assembly.start(root)) as app:
        assert _routes(app.services.state) == ["agent:work:room"]
        assert pending.read_text() == record
        assert not liveness.changing(root)
        assert all(liveness.changing(root.store.home(ProfileId.parse(name))) for name in ("work", "report"))


def test_interrupt_after_peer_commit_still_finishes_on_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = Home.at(tmp_path)
    _seed(root)
    write = Database.write
    with closing(assembly.start(root)) as app:
        def interrupt(db, change):
            result = write(db, change)
            if db is not app.services.state:
                raise KeyboardInterrupt
            return result

        with monkeypatch.context() as patch:
            patch.setattr(Database, "write", interrupt)
            call = Call(Connection(send=lambda _: None), app.services)
            with pytest.raises(KeyboardInterrupt):
                profiles.profiles_rename(call, methods.RenameProfile(name="work", to="report"))
        assert _routes(app.services.state) == ["agent:work:room"]
        assert liveness.changing(root.store.home(ProfileId.parse("report")))
    with closing(assembly.start(root)) as app:
        assert _routes(app.services.state) == ["agent:report:room"]
        assert root.store.read_sticky() == "report"


def test_cli_cannot_remove_or_reuse_a_name_before_recovery(tmp_path: Path) -> None:
    root = Home.at(tmp_path / "home")
    peer = _interrupt(root, "peer")
    root.store.create(ProfileId.parse("other"), lambda path: (path / "config.yaml").touch())
    for args in [("rename", "report", "third"), ("rename", "other", "work"), ("delete", "report", "-y")]:
        done = subprocess.run(
            [str(Path(sys.executable).with_name("hermes")), "-p", "default", "profile", *args],
            env={"HOME": str(tmp_path), "HERMES_HOME": str(root.path), "PATH": os.defpath},
            cwd=tmp_path, capture_output=True, text=True, check=False, timeout=20,
        )
        assert done.returncode == 1, done.stdout + done.stderr
        assert "rename in progress" in done.stdout + done.stderr
        assert peer.path.exists()
    with closing(assembly.start(root)) as app:
        assert _routes(app.services.state) == ["agent:report:room"]
