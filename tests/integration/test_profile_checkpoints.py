"""The absolute path of an agent's workspace changes when Desktop renames its profile."""

import os
from contextlib import closing
from pathlib import Path

import pytest

from hermes.agent.checkpoints import CheckpointStore
from hermes.core.home import Home, ProfileId
from hermes.rpc import assembly, methods
from hermes.rpc.handlers import profiles
from hermes.rpc.server import Call, Connection


def test_renamed_agent_keeps_history_and_safe_restore_without_touching_external_projects(tmp_path: Path) -> None:
    root = Home.at(tmp_path)
    old = root.store.create(ProfileId.parse("lab"), lambda folder: (folder / "config.yaml").touch())
    work, external = old.path / "workspace", tmp_path / "elsewhere"
    store = CheckpointStore.of(old, os.environ)
    for folder in (work, external):
        folder.mkdir()
        (folder / "note.txt").write_text("original")
        assert store.take(folder, "first")
    inside = store.checkpoints(work)
    outside = store.checkpoints(external)
    for name in ("note.txt", "other.txt"):
        changed = work / name
        changed.write_text("agent edits")
        store.record_write(changed)
    (work / "other.txt").write_text("user edits")

    with closing(assembly.start(root)) as app:
        call = Call(Connection(send=lambda _: None), app.services)
        profiles.profiles_rename(call, methods.RenameProfile(name="lab", to="renamed"))

    new = root.store.home(ProfileId.parse("renamed"))
    moved = new.path / "workspace"
    store = CheckpointStore.of(new, os.environ)
    assert store.checkpoints(moved) == inside
    assert store.checkpoints(external) == outside
    assert {item.workdir for item in store.all_checkpoints()} == {str(moved), str(external)}
    result = store.restore(moved, inside[0].hash, safe=True)
    assert result.restored_files == ("note.txt",)
    assert (moved / "note.txt").read_text() == "original"
    assert (moved / "other.txt").read_text() == "user edits"
    assert (external / "note.txt").read_text() == "original"


def test_retry_keeps_later_history_and_newer_safe_restore_entries(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    workspace = old / "work"
    workspace.mkdir(parents=True)
    note = workspace / "note.txt"
    note.write_text("original")
    store = CheckpointStore(old / "checkpoints", os.environ)
    assert store.take(workspace, "before rename")
    original = store.checkpoints(workspace)[0].hash
    note.write_text("first edit")
    store.record_write(note)
    old.rename(new)
    store = CheckpointStore(new / "checkpoints", os.environ)
    moved = new / "work"
    old_ref, = (store.store / "refs" / "hermes").iterdir()
    # A second Git writer prevents deleting the old ref after publishing its successor.
    held = old_ref.with_suffix(".lock")
    held.touch()
    assert store.move_profile(old) == (0, 1)
    assert old_ref.exists()
    assert store.take(moved, "after rename")
    note = moved / "note.txt"
    note.write_text("later edit")
    store.record_write(note)
    history = store.checkpoints(moved)
    assert len(history) == 2
    held.unlink()
    assert store.move_profile(old) == (1, 0)
    assert not old_ref.exists()
    assert store.move_profile(old) == (0, 0)
    assert store.checkpoints(moved) == history
    assert store.restore(moved, original, safe=True).restored_files == ("note.txt",)
    assert note.read_text() == "original"


def test_divergent_checkpoint_history_is_preserved_on_both_sides(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    workspace = old / "work"
    workspace.mkdir(parents=True)
    (workspace / "note").write_text("first")
    store = CheckpointStore(old / "checkpoints", os.environ)
    assert store.take(workspace, "original")
    old.rename(new)
    store = CheckpointStore(new / "checkpoints", os.environ)
    moved = new / "work"
    (moved / "note").write_text("unrelated")
    assert store.take(moved, "independent history")
    before = {p: p.read_bytes() for p in (store.store / "refs" / "hermes").iterdir()}
    assert len(before) == 2
    assert store.move_profile(old) == (0, 1)
    assert all(path.read_bytes() == data for path, data in before.items())
    assert {entry["workdir"] for entry in store.projects()} == {str(workspace), str(moved)}


def test_profile_rename_and_repair_keep_checkpoint_git_in_the_invoking_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from hermes.cli.argv import scan
    from hermes.cli.commands.profile import identity, manage
    from hermes.cli.context import Context

    home = Home.at(tmp_path / "root")
    home.path.mkdir()
    account = tmp_path / "account"
    account.mkdir()
    home.store.create(ProfileId.parse("lab"), lambda folder: (folder / "config.yaml").touch())
    args = SimpleNamespace(profile_action="rename", old_name="lab", new_name="renamed")
    env = {"HOME": str(account), "PATH": os.defpath, "HERMES_CHECKPOINT_TIMEOUT": "21"}
    invocation = scan(["profile", "rename", "lab", "renamed"])
    ctx = Context(invocation, home, env, args)
    observed = []

    def moved(store: CheckpointStore, previous: Path) -> tuple[int, int]:
        environment = store.git.environ
        observed.append((environment.get("HOME"), store.git.timeout, "UNRELATED_PROFILE_VALUE" in environment))
        return 0, 0

    monkeypatch.setenv("UNRELATED_PROFILE_VALUE", "outside")
    monkeypatch.setattr(CheckpointStore, "move_profile", moved)
    assert manage.rename_profile(ctx) == 0
    assert identity.migrate_identity(ctx) == 0
    assert observed == [(str(account), 21, False)] * 2
