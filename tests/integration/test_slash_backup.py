"""`/backup` on the server's host over a generated profile: what the terminal differential cannot compare line for
line (a written archive's path, an imported profile, snapshot counts): export, import as a new profile with its
shell wrapper, snapshots created, listed and pruned, and restore refused with nothing changed."""

import os
from pathlib import Path
from typing import Any

import pytest

from hermes.core.config import yaml
from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.rpc import assembly
from hermes.rpc.handlers.slash import TABLE, ServerHost
from hermes.slash import Surface, dispatch
from hermes.slash.backup_command import RESTORE_REFUSED

STRINGS = Strings.for_profile(Path("/nonexistent"), {}, {})


@pytest.fixture
def backup(tmp_path: Path) -> Any:
    home, user = tmp_path / "home", tmp_path / "user"
    home.mkdir()
    user.mkdir()
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n")
    (home / "SOUL.md").write_text("Be brief.\n")
    app = assembly.start(Home.at(home))
    config: Any = yaml.parse((home / "config.yaml").read_text())
    environ = {**{k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}, "HOME": str(user)}
    host = ServerHost(app.services, None, environ, config, STRINGS, Surface.CLI, home)
    yield (lambda line: dispatch(line, host, TABLE).plain()), home, user
    app.close()


def test_a_profile_exported_then_imported_is_a_new_profile_with_a_wrapper(backup: Any, tmp_path: Path) -> None:
    say, home, user = backup
    out = tmp_path / "shared"
    exported = say(f"/backup export -o {out}")
    assert exported.splitlines()[0] == f"  ✓ Exported 'default' to {out}.tar.gz"
    assert (tmp_path / "shared.tar.gz").is_file()
    imported = say(f"/backup import {out}.tar.gz --name coastal").splitlines()
    assert imported[0] == f"  ✓ Imported profile 'coastal' at {home / 'profiles' / 'coastal'}"
    assert imported[-1] == "  Use it: hermes -p coastal"
    assert (home / "profiles/coastal/SOUL.md").read_text() == "Be brief.\n"
    wrapper = user / ".local/bin/coastal"
    assert imported[1] == f"  Wrapper created: {wrapper}" and wrapper.is_file()
    assert say(f"/backup import {out}.tar.gz --name coastal").startswith("  Error: ")


def test_snapshots_are_created_listed_pruned_and_never_restored_here(backup: Any) -> None:
    say, home, _user = backup
    for label in ("one", "two", "three"):
        assert say(f"/backup snapshot create {label}").startswith("  Snapshot created: ")
    listed = say("/backup snapshot").splitlines()
    assert sorted(line.split()[-1] for line in listed[4:]) == ["one", "three", "two"]   # newest id first
    before = sorted(p.name for p in (home / "state-snapshots").iterdir())
    assert say("/backup snapshot restore 1").strip() == RESTORE_REFUSED
    assert sorted(p.name for p in (home / "state-snapshots").iterdir()) == before
    for count in ("-1", "x"):   # main db3f9482e6: a negative keep would slice away the newest instead
        assert say(f"/backup snapshot prune {count}").strip() == "Usage: /backup snapshot prune [keep-count]"
    assert sorted(p.name for p in (home / "state-snapshots").iterdir()) == before
    assert say("/backup snapshot prune 1").strip() == "Pruned 2 old snapshot(s) (keeping 1)."
    assert len(say("/backup snapshot list").splitlines()) == 5
