"""Filesystem checkpoints on real git and real files: a `Session` whose scripted model writes with
`write_file`, `patch` and `terminal` snapshots its directory, lists, diffs and rolls back; a
restore keeps the user's hand edits; the store bounds itself; `hermes checkpoints` maintenance."""

import json
import os
import subprocess
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import pytest
from tests.e2e.fake_provider import serve

from hermes.agent import CheckpointError, CheckpointsOff, Session, SessionOptions
from hermes.agent.checkpoints import CheckpointPolicy, CheckpointStore, Limits, auto_prune, prune, render_list, status
from hermes.core.config.layers import effective
from hermes.core.config.store import Config
from hermes.core.fs import FileLock
from hermes.core.home import Home

WRITE = {"tool_calls": [{"name": "write_file", "arguments": {"path": "b.txt", "content": "bee\n"}}]}
PATCH = {"tool_calls": [{"name": "patch", "arguments": {"path": "a.txt", "old_string": "one", "new_string": "uno"}}]}
RM = {"tool_calls": [{"name": "terminal", "arguments": {"command": "rm b.txt"}}]}
LS = {"tool_calls": [{"name": "terminal", "arguments": {"command": "ls"}}]}


@contextmanager
def conversation(tmp_path: Path, steps: list[dict], config: str = "", *,
                 checkpoints: bool = True) -> Generator[tuple[Session, Path, Home, dict[str, str]]]:
    home_dir, work = tmp_path / "home", tmp_path / "work"
    home_dir.mkdir(parents=True, exist_ok=True)
    work.mkdir(exist_ok=True)
    (work / "a.txt").write_text("one\n")
    server = serve(steps, tmp_path / "requests.jsonl")
    try:
        (home_dir / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n" + config)
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir),
                   "TZ": "UTC"}
        home = Home.at(home_dir)
        with Session.open(home, environ=environ, cwd=work, options=SessionOptions(checkpoints=checkpoints)) as session:
            yield session, work, home, environ
    finally:
        server.shutdown()
        server.server_close()


def test_each_response_snapshots_once_and_a_rollback_restores_and_takes_the_turn_back(tmp_path: Path) -> None:
    with conversation(tmp_path, [WRITE, PATCH, RM, LS, {"text": "done"}]) as (session, work, _home, _env):
        session.run_turn("edit things")
        listed = session.checkpoints()
        assert [c.reason for c in listed] == ["before terminal: rm b.txt", "before patch", "before write_file"]
        assert (listed[1].files_changed, listed[1].insertions) == (1, 1)  # b.txt came between the two
        assert "-bee" in session.checkpoint_diff("1").diff and "uno" not in session.checkpoint_diff("1").diff
        assert "-one\n+uno" in session.checkpoint_diff("2").diff
        rolled = session.rollback("3")
        assert (work / "a.txt").read_text() == "one\n" and not (work / "b.txt").exists()
        assert rolled.restored.restored_to == listed[2].hash[:8] and rolled.restored.reason == "before write_file"
        assert rolled.turn_undone and not session.transcript.messages
        assert session.checkpoints()[0].reason == f"pre-rollback snapshot (restoring to {listed[2].hash[:8]})"


def test_a_restore_keeps_the_users_hand_edits_unless_asked_for_everything(tmp_path: Path) -> None:
    write_c = {"tool_calls": [{"name": "write_file", "arguments": {"path": "c.txt", "content": "sea\n"}}]}
    with conversation(tmp_path, [WRITE, write_c, {"text": "done"}]) as (session, work, _home, _env):
        session.run_turn("write two files")
        (work / "b.txt").write_text("my own words\n")
        rolled = session.rollback("2").restored  # before write_file of b.txt
        assert rolled.skipped_user_edits == ("b.txt",) and rolled.restored_files == ("c.txt",)
        assert (work / "b.txt").read_text() == "my own words\n" and not (work / "c.txt").exists()
        with_b = session.checkpoints()[1]  # before c.txt was written, b.txt the agent's
        assert session.rollback(with_b.hash, everything=True).restored.restored_files is None
        assert (work / "b.txt").read_text() == "bee\n"


def test_one_file_is_restored_alone(tmp_path: Path) -> None:
    with conversation(tmp_path, [WRITE, PATCH, {"text": "done"}]) as (session, work, _home, _env):
        session.run_turn("edit")
        restored = session.rollback("1", file="a.txt").restored
        assert restored.file == "a.txt" and (work / "a.txt").read_text() == "one\n" and (work / "b.txt").exists()
        with pytest.raises(CheckpointError, match="escapes the working directory"):
            session.rollback("1", file="../x")
        with pytest.raises(CheckpointError, match=r"Invalid checkpoint number. Use 1-\d+."):
            session.rollback("99")


def test_checkpoints_are_off_unless_asked_for(tmp_path: Path) -> None:
    with conversation(tmp_path, [WRITE, {"text": "done"}], checkpoints=False) as (session, _work, home, _env):
        session.run_turn("write")
        with pytest.raises(CheckpointsOff):
            session.checkpoints()
        assert not (home.path / "checkpoints").exists()
    with conversation(tmp_path / "cfg", [WRITE, {"text": "done"}], "checkpoints:\n  enabled: true\n",
                      checkpoints=False) as (session, _work, _home, _env):
        session.run_turn("write")
        assert len(session.checkpoints()) == 1


def test_a_held_store_lock_drops_the_snapshot_without_waiting(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints", {"PATH": os.environ["PATH"], "HOME": "/nonexistent"})
    work = tmp_path / "w"
    work.mkdir()
    (work / "f").write_text("x")
    held, release = threading.Event(), threading.Event()

    def holder() -> None:
        with FileLock(tmp_path / ".checkpoints.lock"):
            held.set()
            release.wait(10)

    thread = threading.Thread(target=holder)
    thread.start()
    held.wait(5)
    try:
        started = time.monotonic()
        assert store.take(work, "before write_file") is False and time.monotonic() - started < 1
        with pytest.raises(CheckpointError, match="checkpoint store is busy"):
            store.diff(work, "abcd")
    finally:
        release.set()
        thread.join()
    assert store.take(work, "before write_file") is True


def test_the_store_bounds_snapshots_and_never_stages_large_files(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints", {"PATH": os.environ["PATH"], "HOME": "/nonexistent"},
                            Limits(max_snapshots=3, max_file_size_mb=1))
    work = tmp_path / "w"
    work.mkdir()
    (work / "big.bin").write_bytes(b"\0" * (1024 * 1024 + 1))
    (work / "node_modules").mkdir()
    (work / "node_modules" / "x.js").write_text("x")
    for i in range(5):
        (work / "f.txt").write_text(f"{i}\n")
        assert store.take(work, f"snap {i}")
    assert not store.take(work, "nothing changed")
    listed = store.checkpoints(work)
    assert [c.reason for c in listed] == ["snap 4", "snap 3", "snap 2"]
    files = subprocess.run(["git", "ls-tree", "-r", "--name-only", listed[0].hash], capture_output=True, text=True,
                           env={**os.environ, "GIT_DIR": str(store.store)}, check=True).stdout.split()
    assert files == ["f.txt"]
    assert "3. " in render_list(listed, str(work)) and "/rollback diff <N>" in render_list(listed, str(work))


def test_maintenance_prunes_stale_and_orphan_projects_and_auto_prune_runs_once_per_interval(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "checkpoints", {"PATH": os.environ["PATH"], "HOME": "/nonexistent"})
    live, gone, old = tmp_path / "live", tmp_path / "gone", tmp_path / "old"
    for work in (live, gone, old):
        work.mkdir()
        (work / "f").write_text(work.name)
        assert store.take(work, "before write_file")
    meta = next(store.store.glob("projects/*.json"))
    for path in store.store.glob("projects/*.json"):
        data = json.loads(path.read_text())
        if data["workdir"] == str(old):
            meta = path
            path.write_text(json.dumps({**data, "last_touch": time.time() - 30 * 86400}))
    subprocess.run(["rm", "-rf", str(gone)], check=True)
    before = status(store)
    assert before.project_count == 3 and sorted(p.exists for p in before.projects) == [False, True, True]
    policy = CheckpointPolicy.from_config(_config({"checkpoints": {"enabled": True}}))
    unattended = auto_prune(store, policy)
    assert (unattended.deleted_stale, unattended.deleted_orphan) == (1, 0) and not meta.exists()
    assert auto_prune(store, policy).skipped
    swept = prune(store, retention_days=7, delete_orphans=True)
    assert (swept.deleted_orphan, swept.errors) == (1, 0)
    assert [p.workdir for p in status(store).projects] == [str(live)] and store.checkpoints(live)


def test_undo_starts_at_the_first_edit_even_after_a_slow_model_reply(tmp_path: Path, monkeypatch) -> None:
    """The prompt arrives well before the first tool. Two edits then share a Git second."""
    from hermes.agent.checkpoints import store as snapshots

    store = CheckpointStore(tmp_path / "checkpoints", {"PATH": os.environ["PATH"], "HOME": "/nonexistent"})
    work = tmp_path / "work"
    work.mkdir()
    (work / "first").write_text("first")
    for moment, name in [(100.25, "previous"), (110.31, "one"), (110.89, "two")]:
        monkeypatch.setattr(snapshots.time, "time", lambda at=moment: at)
        assert store.take(work, f"before {name}")
        (work / name).write_text(name)
    assert store.changed_since(work, 99) == ["one", "previous", "two"]
    assert store.changed_since(work, 101.8) == ["one", "two"]
    assert store.changed_since(work, 110.6) == ["two"]
    assert store.changed_since(work, 110.9) == []


def test_undo_names_the_files_the_undone_turns_changed(tmp_path: Path) -> None:
    write_c = {"tool_calls": [{"name": "write_file", "arguments": {"path": "c.txt", "content": "sea\n"}}]}
    steps = [WRITE, {"text": "one"}, write_c, {"text": "two"}, {"text": "three"}]
    with conversation(tmp_path, steps) as (session, _work, _home, _env):
        session.run_turn("write b")
        session.run_turn("write c")
        assert session.undo_changes(1) == ["c.txt"] and session.undo_changes(2) == ["b.txt", "c.txt"]
        session.run_turn("say three")
        assert session.undo_changes(1) == []


def _config(data: dict) -> Config:
    return Config(effective(data, lookup=lambda _k: None), data)
