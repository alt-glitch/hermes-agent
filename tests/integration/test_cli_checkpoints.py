"""A preview binds the user's consent even if the filesystem changes while waiting for an answer."""

import io
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.agent.checkpoints import CheckpointStore
from hermes.cli.argv import scan
from hermes.cli.entry import run


def _run(home: Path, *args: str) -> int:
    return run(scan(["--safe-mode", "checkpoints", *args]), {"HOME": str(home.parent), "HERMES_HOME": str(home),
                                                             "PATH": os.environ["PATH"]})


def test_orphan_after_confirmation_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
    home, live = tmp_path / "home", tmp_path / "live"
    live.mkdir()
    store = CheckpointStore(home / "checkpoints", os.environ)
    (live / "file").write_text("my edits")
    assert store.take(live, "before write")
    missing = store.base / "missing"
    missing.mkdir()
    (missing / "HEAD").write_text("ref: refs/heads/master")

    class Confirmation(io.StringIO):
        def readline(self, size: int = -1, /) -> str:
            live.rename(tmp_path / "moved")
            return super().readline(size)

    monkeypatch.setattr(sys, "stdin", Confirmation("yes\n"))
    assert _run(home, "prune") == 0
    output = capsys.readouterr().out
    assert "1 orphan checkpoint" in output and "Deleted orphan:  1" in output
    assert not missing.exists() and not live.exists()
    assert len(store.projects()) == 1
    assert _run(home, "prune", "--force") == 0
    assert not store.projects()


def test_clear_legacy_does_not_change_target_permissions(tmp_path: Path) -> None:
    target = tmp_path / "outside"
    target.mkdir()
    (target / "work").write_text("safe")
    target.chmod(0o755)
    mode = stat.S_IMODE(target.stat().st_mode)
    home = tmp_path / "home"
    archive = home / "checkpoints" / "legacy-1"
    archive.parent.mkdir(parents=True)
    archive.symlink_to(target, target_is_directory=True)
    assert _run(home, "clear-legacy", "-f") == 2
    assert stat.S_IMODE(target.stat().st_mode) == mode
    assert (target / "work").read_text() == "safe"


def test_corrupt_timestamp_is_never_stale(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home, live = tmp_path / "home", tmp_path / "live"
    live.mkdir()
    (live / "file").write_text("my edits")
    store = CheckpointStore(home / "checkpoints", os.environ)
    assert store.take(live, "before write")
    meta = next((store.store / "projects").glob("*.json"))
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "last_touch": "NaN"}))
    assert _run(home, "status") == 0
    assert "—  live" in capsys.readouterr().out
    assert _run(home, "prune", "--force") == 0
    assert meta.exists()


def test_clear_refuses_busy_store(tmp_path: Path) -> None:
    home = tmp_path / "home"
    store = CheckpointStore(home / "checkpoints", os.environ)
    legacy = store.base / "legacy-1"
    legacy.mkdir(parents=True)
    with store.locked():
        env = {"HOME": str(tmp_path), "HERMES_HOME": str(home), "PATH": os.environ["PATH"]}
        result = subprocess.run([Path(sys.executable).with_name("hermes"), "checkpoints", "clear", "--force"],
                                env=env, capture_output=True, text=True, timeout=30)
        assert result.returncode == 2 and "Could not clear" in result.stdout
    assert legacy.exists()
    assert _run(home, "clear", "--force") == 0
    assert not store.base.exists()
