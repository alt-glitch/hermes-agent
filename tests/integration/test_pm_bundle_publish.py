"""Run the real bundle publication path around a small locally staged package."""

import argparse
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pm.disk import fs
from pm.environments import bundle


@pytest.fixture(autouse=True)
def stage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bundle, "_commit", lambda *args: "a" * 40)
    monkeypatch.setattr(bundle, "_stamp", lambda *args: {"payload": "runtime"})
    monkeypatch.setattr(bundle, "_repo", lambda checkout, commit, dest: dest.mkdir())

    def store(session: object, dest: Path) -> list[SimpleNamespace]:
        dest.mkdir()
        (dest / "store.json").write_text("{}")
        return [SimpleNamespace(package=n, name=n, version="0") for n in ("python", "uv")]

    monkeypatch.setattr(bundle, "_store", store)
    monkeypatch.setattr(bundle, "_venv", lambda session, staging, *args: (staging / "venv").mkdir())
    if os.name == "nt":
        # Use the host to mint the launcher. Our empty store has no python.exe.
        mint, python = bundle._mint, Path(getattr(sys, "_base_executable", sys.executable))
        monkeypatch.setattr(bundle, "_mint", lambda _, *args: mint(python, *args))


def _build(out: Path) -> int:
    return bundle.bundle(argparse.Namespace(out=str(out), cache=None, ref="HEAD"))


def test_unknown_directory_and_fixed_staging_sibling_survive(tmp_path: Path) -> None:
    out = tmp_path / "payload"
    out.mkdir()
    old = out / "note"
    old.write_text("mine")
    staging = tmp_path / ".payload.staging"
    staging.mkdir()
    (staging / "note").write_text("other")
    assert _build(out) == 1
    assert old.read_text() == "mine"
    assert (staging / "note").read_text() == "other"
    assert _build(tmp_path / "new") == 0


@pytest.mark.platforms("posix")
def test_link_never_redirects_build(tmp_path: Path) -> None:
    other = tmp_path / "other"
    assert _build(other) == 0
    note = other / "note"
    note.touch()
    out = tmp_path / "payload"
    out.symlink_to(other, target_is_directory=True)
    assert _build(out) == 1
    assert note.is_file() and out.is_symlink()


def test_only_replace_a_compatible_package(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "payload"
    out.mkdir()
    assert _build(out) == 0
    note = out / "note"
    note.write_text("mine")
    manifest = out / "manifest.json"
    stamp = manifest.read_bytes()
    manifest.write_text(json.dumps({**json.loads(stamp), "target": "wrong-architecture"}))
    assert _build(out) == 1 and note.exists()
    manifest.write_bytes(stamp)
    assert _build(out) == 0
    saved, = (path.parent for path in tmp_path.glob("*/note"))
    assert saved != out and str(saved) in capsys.readouterr().out
    assert (saved / "note").read_text() == "mine" and manifest.read_bytes() == stamp


def test_flush_failure_leaves_prior_tree_available(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "payload"
    assert _build(out) == 0
    note = out / "note"
    note.touch()

    def full(path: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(fs, "sync_tree", full)
    assert _build(out) == 1
    assert note.exists()


@pytest.mark.platforms("posix")
def test_parent_replaced_while_flushing_cannot_redirect_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent, moved, foreign = (tmp_path / name for name in ("parent", "moved", "other"))
    foreign.mkdir()
    out = parent / "payload"
    assert _build(out) == 0
    (out / "note").write_text("kept")

    def swap(path: Path) -> None:
        parent.rename(moved)
        parent.symlink_to(foreign, target_is_directory=True)
        (foreign / path.name).mkdir()
        (foreign / path.name / "note").write_text("untouched")

    monkeypatch.setattr(fs, "sync_tree", swap)
    assert _build(out) == 1
    assert (moved / "payload/note").read_text() == "kept"
    assert not out.exists()
    assert [path.read_text() for path in foreign.glob("*/note")] == ["untouched"]


@pytest.mark.platforms("posix")
def test_package_directory_preserves_the_builds_umask(tmp_path: Path) -> None:
    # A runtime copied from a root builder must remain traversable by the service user.
    normal = tmp_path / "normal"
    normal.mkdir()
    out = tmp_path / "payload"
    assert _build(out) == 0
    assert out.stat().st_mode == normal.stat().st_mode


def test_missing_manifest_during_flush_cannot_replace_the_previous_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = tmp_path / "payload"
    assert _build(out) == 0
    (out / "note").touch()

    def damage(path: Path) -> None:
        (path / "manifest.json").unlink()

    monkeypatch.setattr(fs, "sync_tree", damage)
    assert _build(out) == 1
    assert (out / "manifest.json").exists() and (out / "note").exists()


def test_windows_rollback_retains_the_previous_tree_and_names_it_if_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pm.disk.payload import _windows_publish
    from pm.errors import InstallError

    out, new, prior = (tmp_path / name for name in ("payload", "new", ".payload.previous-123"))
    assert _build(out) == 0
    new.mkdir()
    note = out / "note"
    note.write_text("keep")
    rename = Path.rename

    def fail(path: Path, target: Path) -> Path:
        if path == new:
            raise PermissionError("busy")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail)
    with pytest.raises(PermissionError, match="busy"):
        _windows_publish(new, out, prior, lambda: None)
    assert note.read_text() == "keep" and not prior.exists()

    def blocked(path: Path, target: Path) -> Path:
        if target == out:
            raise PermissionError("held by scanner")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", blocked)
    with pytest.raises(InstallError) as exc:
        _windows_publish(new, out, prior, lambda: None)
    assert str(prior) in str(exc.value)
    assert (prior / "note").read_text() == "keep"
    monkeypatch.setattr(Path, "rename", rename)
    assert _build(out) == 0
    assert (prior / "note").read_text() == "keep" and (out / "manifest.json").is_file()


@pytest.mark.platforms("posix")
def test_interruption_immediately_after_swap_keeps_both_packages_and_reports_recovery_on_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from pm.disk import payload

    out = tmp_path / "payload"
    assert _build(out) == 0
    (out / "prior").write_text("kept")
    swap = payload._rename

    def interrupt(parent: int, old: str, new: str, *, exchange: bool) -> None:
        swap(parent, old, new, exchange=exchange)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(payload, "_rename", interrupt)
        with pytest.raises(KeyboardInterrupt):
            _build(out)
    assert (out / "manifest.json").is_file() and not (out / "prior").exists()
    saved, = tmp_path.glob(".payload.previous-*/prior")
    assert saved.read_text() == "kept"
    assert _build(out) == 0
    assert saved.read_text() == "kept"
    assert "Prior builds" in capsys.readouterr().out
