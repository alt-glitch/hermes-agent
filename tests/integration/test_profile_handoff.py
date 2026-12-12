"""Real gateway leases and RPC handlers, including an editor going away during unroute."""

import os
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from hermes.core import liveness, proc
from hermes.core.home import Home, ProfileId, ProfileState
from hermes.rpc import assembly, methods
from hermes.rpc.handlers import profiles
from hermes.rpc.server import Call, Connection, Fail


def _lease(home: Home) -> proc.Lease:
    lease = liveness.claim_gateway(home, timeout=1)
    assert isinstance(lease, proc.Lease)
    return lease


@pytest.fixture
def peer(tmp_path: Path) -> Home:
    root = Home.at(tmp_path)
    peer = root.store.create(ProfileId.parse("work"), lambda path: (path / "config.yaml").touch())
    root.store.write_sticky(peer.profile)
    return peer


def _intact(home: Home) -> None:
    assert home.store.state(home.profile) is ProfileState.LIVE
    assert home.store.read_sticky() == "work"
    assert not liveness.changing(home)


def test_standalone_owner_and_timeout_keep_home_and_default(peer: Home) -> None:
    root = Home.at(peer.root)
    with closing(assembly.start(root)) as app, _lease(peer):
        call = Call(Connection(send=lambda _: None), app.services)
        with pytest.raises(Fail, match="stop it first"):
            profiles.profiles_delete(call, methods.ProfileRef(name="work"))
        with pytest.raises(Fail, match="stop it first"):
            profiles.profiles_rename(call, methods.RenameProfile(name="work", to="new"))
        _intact(peer)
        with (_lease(root), pytest.raises(Fail, match="still releasing"),
              profiles._release_profile(call, peer, timeout=0)):
            pytest.fail("changed while still serving")
        _intact(peer)


def test_interrupted_change_blocks_racing_start_and_gives_the_name_back(peer: Home) -> None:
    root = Home.at(peer.root)
    with closing(assembly.start(root)) as app, _lease(root), _lease(peer), ThreadPoolExecutor() as pool:
        connection = Connection(send=lambda _: None)
        call = Call(connection, app.services)
        future = pool.submit(profiles.profiles_delete, call, methods.ProfileRef(name="work"))
        deadline = time.monotonic() + 4
        while not liveness.changing(peer):
            assert time.monotonic() < deadline and not future.done()
            time.sleep(0.01)
        try:
            assert liveness.claim_gateway(peer, timeout=1) is None
            with pytest.raises(Fail, match="being changed"):
                profiles.profiles_rename(call, methods.RenameProfile(name="work", to="other"))
        finally:
            connection.closed = True
        with pytest.raises(Fail, match="disconnected"):
            future.result(timeout=3)
        _intact(peer)
    with _lease(peer):
        assert liveness.gateway(peer.path) is not None


def test_stale_start_cannot_recreate_moved_home_and_failed_move_allows_retry(peer: Home) -> None:
    root = Home.at(peer.root)
    with closing(assembly.start(root)) as app:
        call = Call(Connection(send=lambda _: None), app.services)
        with pytest.raises(OSError, match="interrupted"), profiles._release_profile(call, peer):
            raise OSError("interrupted")
        _intact(peer)
        profiles.profiles_rename(call, methods.RenameProfile(name="work", to="other"))
        assert liveness.claim_gateway(peer, timeout=1) is None
        assert not peer.path.exists()
        assert peer.store.read_sticky() == "other"


@pytest.mark.platforms("posix")
def test_editor_crash_releases_pending_change_without_leaving_a_parked_profile(peer: Home) -> None:
    source = """
import os, sys
from hermes.core import liveness
from hermes.core.home import Home
with liveness.change_lock(Home.at(sys.argv[1])):
    os._exit(11)
"""
    done = subprocess.run([sys.executable, "-c", source, str(peer.path)], check=False, timeout=8)
    assert done.returncode == 11
    _intact(peer)
    with _lease(peer) as claimed:
        assert claimed.record.owner.pid == os.getpid()


def test_standalone_start_cannot_apply_old_credentials_to_a_replacement(peer: Home) -> None:
    from hermes.gateway.process.serve import ConfigError, claim

    identity = peer.path.stat()
    peer.store.rename(peer.profile, ProfileId.parse("old"))
    peer.store.create(peer.profile, lambda path: (path / "config.yaml").touch())
    with pytest.raises(ConfigError):
        claim(peer, replace=False, expected=identity)
    with _lease(peer):
        assert liveness.gateway(peer.path) is not None


def test_failed_history_move_restores_name_routes_and_active_profile(peer: Home) -> None:
    from hermes.store.sessions import open_state

    old, new = "agent:work:loopback:dm:c1", "agent:report:loopback:dm:c1"
    with closing(open_state(peer.path)) as db:
        db.write(lambda conn: conn.execute("INSERT INTO sessions (id,source,session_key,profile_name,started_at) "
                                           "VALUES ('session1','loopback',?,'work',1)", (old,)))
        db.write(lambda conn: conn.execute("CREATE TRIGGER fail_history BEFORE UPDATE ON sessions "
                                           "BEGIN SELECT RAISE(ABORT, 'history blocked'); END"))
    target = peer.store.home(ProfileId.parse("report"))
    with closing(assembly.start(Home.at(peer.root))) as app:
        call = Call(Connection(send=lambda _: None), app.services)
        root = app.services.state
        root.write(lambda c: c.execute("INSERT INTO gateway_routing VALUES ('',?,'{}',1)", (old,)))

        def routes() -> list[str]:
            return root.read(lambda c: [row[0] for row in c.execute("SELECT session_key FROM gateway_routing")])

        params = methods.RenameProfile(name="work", to="report")
        with pytest.raises(Fail, match="history blocked"):
            profiles.profiles_rename(call, params)
        assert routes() == [old]
        _intact(peer)
        assert not target.path.exists() and not liveness.changing(target)
        with closing(sqlite3.connect(peer.path / "state.db")) as conn:
            assert conn.execute("SELECT session_key, profile_name FROM sessions").fetchone() == (old, "work")
            conn.execute("DROP TRIGGER fail_history")
        root.write(lambda c: c.execute("INSERT INTO gateway_routing VALUES ('',?,'{}',1)", (new,)))
        with pytest.raises(Fail, match="collision"):
            profiles.profiles_rename(call, params)
        assert set(routes()) == {old, new}
        _intact(peer)
        root.write(lambda c: c.execute("DELETE FROM gateway_routing WHERE session_key = ?", (new,)))
        profiles.profiles_rename(call, params)
        assert routes() == [new]
        with closing(sqlite3.connect(target.path / "state.db")) as conn:
            assert conn.execute("SELECT session_key, profile_name FROM sessions").fetchone() == (new, "report")
        assert "work" in (target.path / "profile.yaml").read_text()
        assert target.store.read_sticky() == "report"
        with _lease(target):
            assert liveness.gateway(target.path) is not None

        root.write(lambda c: c.execute("CREATE TRIGGER fail_clear BEFORE DELETE ON gateway_routing "
                                       "BEGIN SELECT RAISE(ABORT, 'blocked purge'); END"))
        with pytest.raises(Fail, match="blocked purge"):
            profiles.profiles_delete(call, methods.ProfileRef(name="report"))
        assert routes() == [new] and target.store.state(target.profile) is ProfileState.LIVE
        root.write(lambda c: c.execute("DROP TRIGGER fail_clear"))
        assert profiles.profiles_delete(call, methods.ProfileRef(name="report")).deleted
        assert not routes() and not target.path.exists()


def test_interrupted_move_fences_both_names_through_recovery(peer: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.core.home import ProfileExists

    target = peer.store.home(ProfileId.parse("new"))
    with closing(assembly.start(Home.at(peer.root))) as app:
        call = Call(Connection(send=lambda _: None), app.services)
        root = app.services.state
        root.write(lambda c: c.execute("INSERT INTO gateway_routing VALUES ('','agent:work:chat','{}',1)"))

        def interrupt(path: Path) -> None:
            assert path == target.path and not peer.path.exists()
            assert liveness.claim_gateway(target, timeout=0) is None
            assert liveness.claim_gateway(peer, timeout=0) is None
            with pytest.raises(ProfileExists):
                peer.store.create(peer.profile, lambda folder: (folder / "config.yaml").touch())
            raise KeyboardInterrupt

        monkeypatch.setattr(profiles.profile_moves, "open_existing_state", interrupt)
        with pytest.raises(KeyboardInterrupt):
            profiles.profiles_rename(call, methods.RenameProfile(name="work", to="new"))
        route = root.read(lambda c: c.execute("SELECT session_key FROM gateway_routing").fetchone()[0])
        assert route == "agent:work:chat"
        _intact(peer)
        assert peer.store.state(target.profile) is ProfileState.ABSENT
        with _lease(peer):
            assert liveness.gateway(peer.path) is not None


def test_failed_directory_delete_keeps_routes_for_repair(peer: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.core.home import ProfileStore

    def fail(_store: ProfileStore, _profile: ProfileId) -> None:
        raise PermissionError("read only")

    with closing(assembly.start(Home.at(peer.root))) as app:
        call = Call(Connection(send=lambda _: None), app.services)
        root = app.services.state
        root.write(lambda c: c.execute("INSERT INTO gateway_routing VALUES ('','agent:work:chat','{}',1)"))
        monkeypatch.setattr(ProfileStore, "delete", fail)
        with pytest.raises(PermissionError):
            profiles.profiles_delete(call, methods.ProfileRef(name="work"))
        route = root.read(lambda c: c.execute("SELECT session_key FROM gateway_routing").fetchone()[0])
        assert route == "agent:work:chat"
        _intact(peer)


def test_create_preserves_a_retired_shell_still_owned_by_a_gateway(peer: Home) -> None:
    root = Home.at(peer.root)
    peer.store.delete(peer.profile)
    peer.path.mkdir()
    assert peer.store.state(peer.profile) is ProfileState.RETIRED_SHELL
    with closing(assembly.start(root)) as app:
        call = Call(Connection(send=lambda _: None), app.services)
        request = methods.CreateProfile(name="work")
        lease = proc.acquire(peer.path / "gateway.lock")
        assert isinstance(lease, proc.Lease)
        with lease:
            with pytest.raises(Fail, match="running gateway"):
                profiles.profiles_create(call, request)
            assert liveness.gateway(peer.path) is not None
        assert peer.store.state(peer.profile) is ProfileState.RETIRED_SHELL
        assert profiles.profiles_create(call, request).name == "work"
