"""The CLI's repair instructions must be executable after rename and delete have landed."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from hermes.core import liveness, proc
from hermes.core.home import Home, ProfileId
from hermes.store.sessions import open_state


def _run(root: Home, *args: str, expected: int = 0) -> str:
    done = subprocess.run(
        [str(Path(sys.executable).with_name("hermes")), "profile", *args],
        env={"HOME": str(root.root.parent), "HERMES_HOME": str(root.path), "PATH": os.defpath, "NO_COLOR": "1"},
        cwd=root.root.parent, capture_output=True, text=True, check=False, timeout=20,
    )
    assert done.returncode == expected, done.stdout + done.stderr
    return done.stdout + done.stderr


@pytest.fixture
def renamed(tmp_path: Path) -> Home:
    root = Home.at(tmp_path / "home")
    target = root.store.create(ProfileId.parse("new"), lambda folder: (folder / "config.yaml").touch())
    with closing(open_state(root.path)) as state:
        state.write(lambda conn: conn.executemany("INSERT INTO gateway_routing VALUES ('',?,'{}',1)",
                                                  [("agent:old:room",), ("agent:other:room",)]))
    with closing(open_state(target.path)) as state:
        state.write(lambda db: db.execute("INSERT INTO sessions(id, source, session_key, profile_name, started_at) "
                                          "VALUES ('chat', 'loopback', 'agent:old:room', 'old', 1)"))
    return root


def _routes(home: Home) -> set[str]:
    with closing(sqlite3.connect(home.path / "state.db")) as db:
        return {row[0] for row in db.execute("SELECT session_key FROM gateway_routing")}


def test_cli_retries_both_identity_changes_without_recreating_homes(renamed: Home) -> None:
    target = renamed.store.home(ProfileId.parse("new"))
    for _ in range(2):
        assert _run(renamed, "migrate-identity", "old", "new") == "✓ Session/routing identity migrated: old → new\n"
        assert _routes(renamed) == {"agent:new:room", "agent:other:room"}
        with closing(sqlite3.connect(target.path / "state.db")) as db:
            assert db.execute("SELECT session_key, profile_name FROM sessions").fetchall() == [
                ("agent:new:room", "new")]
    renamed.store.delete(target.profile)
    for _ in range(2):
        assert _run(renamed, "purge-identity", "new") == "✓ Session/routing identity purged: new\n"
        assert _routes(renamed) == {"agent:other:room"}
        assert not target.path.exists()


def test_cli_never_moves_or_purges_a_reused_profile_name(renamed: Home) -> None:
    renamed.store.create(ProfileId.parse("old"), lambda folder: (folder / "config.yaml").touch())
    for args in [("migrate-identity", "old", "new"), ("purge-identity", "old")]:
        assert "Profile 'old' exists" in _run(renamed, *args, expected=1)
        assert _routes(renamed) == {"agent:old:room", "agent:other:room"}


def test_cli_identity_collision_is_retryable_and_an_independent_gateway_is_never_stopped(renamed: Home) -> None:
    target = renamed.store.home(ProfileId.parse("new"))
    args = "migrate-identity", "old", "new"
    lease = liveness.claim_gateway(target, timeout=0)
    assert isinstance(lease, proc.Lease)
    with lease:
        assert "gateway" in _run(renamed, *args, expected=1)
        assert liveness.gateway(target.path) is not None
        assert _routes(renamed) == {"agent:old:room", "agent:other:room"}
    with closing(sqlite3.connect(renamed.path / "state.db", isolation_level=None)) as db:
        db.execute("INSERT INTO gateway_routing VALUES ('','agent:new:room','{}',1)")
        output = _run(renamed, *args, expected=1)
        assert "ValueError: profile routing collision" in output and "hermes profile migrate-identity old new" in output
        assert _routes(renamed) == {"agent:old:room", "agent:new:room", "agent:other:room"}
        db.execute("DELETE FROM gateway_routing WHERE session_key = 'agent:new:room'")
    _run(renamed, *args)
    assert _routes(renamed) == {"agent:new:room", "agent:other:room"}


def test_repair_does_not_rekey_a_sibling_history_linked_into_the_replacement(renamed: Home) -> None:
    target = renamed.store.home(ProfileId.parse("new"))
    sibling = renamed.store.create(ProfileId.parse("other"), lambda path: (path / "config.yaml").touch())
    shared = sibling.path / "state.db"
    os.link(target.path / "state.db", shared)
    assert "linked history" in _run(renamed, "migrate-identity", "old", "new", expected=1)
    assert _routes(renamed) == {"agent:old:room", "agent:other:room"}
    with closing(sqlite3.connect(shared)) as db:
        assert db.execute("SELECT session_key, profile_name FROM sessions").fetchall() == [("agent:old:room", "old")]
