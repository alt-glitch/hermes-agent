"""Real gateway leases and RPC handlers, including an editor going away during unroute."""

import os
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
