"""Recoverable skill snapshots through the installed curator commands."""

import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from tests.integration.test_profile_ownership import _mark
from tests.integration.test_tools_skill_manage import skill

from hermes.core import fs
from hermes.core.config.store import Config
from hermes.core.config.views import CuratorBackupSection
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.knowledge.skills import curator_backup


def command(root: Path, *args: str, code: int = 0) -> str:
    result = subprocess.run([sys.executable, "-I", "-m", "hermes.cli", "curator", *args],
                            env={**os.environ, "HOME": str(root), "HERMES_HOME": str(root)},
                            cwd=root, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert result.returncode == code, (args, result.stderr, result.stdout)
    return result.stdout


def fixture(root: Path) -> Path:
    local = root / "skills"
    for name in (".hub", ".git", ".archive", ".locks", "tea/node_modules", "tea/.git", "tea/.venv"):
        directory = local / name
        directory.mkdir(parents=True)
        (directory / "ignored").write_text("skip")
    (local / "tea" / "SKILL.md").write_text(skill("tea"))
    (local / "tea" / "venv").write_text("ordinary file")
    (local / ".usage.json").write_text('{"tea":{"pinned":true}}')
    (local / ".curator_ledger.jsonl").write_text('{"id":"old"}\n')
    cron = root / "cron"
    cron.mkdir()
    (cron / "jobs.json").write_text('{"jobs":[{"id":"brew","skill":"tea"}]}', encoding="utf-8-sig")
    return local


def test_manual_snapshot_and_listing(tmp_path: Path) -> None:
    local = fixture(tmp_path)
    assert command(tmp_path, "rollback", "--list") == "No curator snapshots yet.\n"
    output = command(tmp_path, "backup", "--reason", "before rename")
    snapshot = local / ".curator_backups" / output.strip().split("/")[-1]
    assert output == f"curator: snapshot created at ~/.hermes/skills/.curator_backups/{snapshot.name}\n"
    manifest = json.loads((snapshot / "manifest.json").read_text())
    assert manifest["reason"] == "before rename" and manifest["skill_files"] == 1
    assert manifest["id"] == snapshot.name and manifest["archive"] == "skills.tar.gz"
    assert manifest["archive_bytes"] == (snapshot / "skills.tar.gz").stat().st_size
    assert manifest["cron_jobs"] == {"backed_up": True, "jobs_count": 1}
    assert (snapshot / "cron-jobs.json").read_bytes() == b'{"jobs":[{"id":"brew","skill":"tea"}]}'
    with tarfile.open(snapshot / "skills.tar.gz") as archive:
        assert sorted(archive.getnames()) == [".usage.json", "tea", "tea/SKILL.md", "tea/venv"]
        file = archive.extractfile("tea/SKILL.md")
        assert file and file.read().decode() == skill("tea")
    listing = command(tmp_path, "rollback", "--list")
    assert snapshot.name in listing and "before rename" in listing and "skills" in listing


def test_disabled_backup_is_not_a_success(tmp_path: Path) -> None:
    local = fixture(tmp_path)
    (tmp_path / "config.yaml").write_text("curator:\n  backup:\n    enabled: false\n")
    assert "curator.backup.enabled: false" in command(tmp_path, "backup", code=1)
    assert not (local / ".curator_backups").exists()


def _options() -> CuratorBackupSection:
    return Config({"curator": {"backup": {"keep": 1}}}).view(CuratorBackupSection)


def test_sync_failure_keeps_the_previous_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    first = curator_backup.snapshot(owner, _options(), "first")
    before = (first / "skills.tar.gz").read_bytes()
    sync = fs.fsync_dir

    def failing(path: str | os.PathLike[str]) -> None:
        if Path(path) == local:
            raise OSError("disk failure")
        sync(path)

    monkeypatch.setattr(fs, "fsync_dir", failing)
    with pytest.raises(OSError, match="disk failure"):
        curator_backup.snapshot(owner, _options(), "failed")
    assert (first / "skills.tar.gz").read_bytes() == before


def test_only_complete_unprotected_snapshots_are_pruned(tmp_path: Path) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    first = curator_backup.snapshot(owner, _options(), "kept by rollback")
    occupied = local / ".curator_backups" / "2000-01-01T00-00-00Z"
    occupied.mkdir()
    other = occupied / "notes"
    other.write_text("not a backup")
    second = curator_backup.snapshot(owner, _options(), "second", protect=first.name)
    assert second != first and first.is_dir()
    third = curator_backup.snapshot(owner, _options(), "third", protect=first.name)
    assert [row.path for row in curator_backup.available(owner)] == [third, first]
    assert not second.exists() and other.read_text() == "not a backup"
    assert (local / ".curator_ledger.jsonl").read_text() == '{"id":"old"}\n'


def test_redirected_snapshot_root_is_refused_and_linked_credentials_are_omitted(tmp_path: Path) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    elsewhere = tmp_path / "outside"
    elsewhere.mkdir()
    backups = local / ".curator_backups"
    backups.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ValueError, match="link"):
        curator_backup.snapshot(owner, _options(), "blocked")
    assert not list(elsewhere.iterdir())
    backups.unlink()
    jobs = tmp_path / "cron" / "jobs.json"
    jobs.unlink()
    jobs.symlink_to(local / "tea" / "SKILL.md")
    fresh = curator_backup.snapshot(owner, _options(), "no linked jobs")
    assert not (fresh / "cron-jobs.json").exists()
    assert not json.loads((fresh / "manifest.json").read_bytes())["cron_jobs"]["backed_up"]


def test_a_new_owner_cannot_publish_or_prune_a_pending_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    first = curator_backup.snapshot(owner, _options(), "first")
    pack = curator_backup._pack

    def handoff(root: Path, path: Path) -> int:
        count = pack(root, path)
        _mark(tmp_path, "default")
        return count

    monkeypatch.setattr(curator_backup, "_pack", handoff)
    with pytest.raises(ValueError, match="runs elsewhere"):
        curator_backup.snapshot(owner, _options(), "aborted")
    assert list((local / ".curator_backups").iterdir()) == [first]


def test_replaced_snapshot_directory_cannot_receive_or_lose_another_workers_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    pack = curator_backup._pack
    destination = local / ".curator_backups"
    moved = tmp_path / "old-snapshots"
    colliding: list[Path] = []

    def swap(root: Path, path: Path) -> int:
        count = pack(root, path)
        destination.rename(moved)
        path.parent.mkdir(parents=True)
        other = path.parent / "other"
        other.write_text("replacement")
        colliding.append(other)
        return count

    monkeypatch.setattr(curator_backup, "_pack", swap)
    with pytest.raises((ValueError, OSError)):
        curator_backup.snapshot(owner, _options(), "aborted")
    assert colliding[0].read_text() == "replacement"
    assert list(colliding[0].parent.iterdir()) == colliding


@pytest.mark.parametrize("field,bad", [("id", "different"), ("skill_files", -1), ("skill_files", True),
                                        ("archive_bytes", "1"), ("archive", "../skills.tar.gz")])
def test_malformed_snapshot_is_never_an_automatic_prune_target(
    tmp_path: Path, field: str, bad: str | int,
) -> None:
    fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    first = curator_backup.snapshot(owner, _options(), "first")
    manifest = first / "manifest.json"
    data = json.loads(manifest.read_bytes())
    data[field] = bad
    manifest.write_text(json.dumps(data))
    second = curator_backup.snapshot(owner, _options(), "second")
    assert [row.path for row in curator_backup.available(owner)] == [second]
    assert (first / "skills.tar.gz").is_file() and json.loads(manifest.read_bytes()) == data


def test_handoff_during_prune_keeps_both_snapshots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    first = curator_backup.snapshot(owner, _options(), "first")
    available = curator_backup.available

    def handoff(bound: ProfileOwner) -> list[curator_backup.Snapshot]:
        rows = available(bound)
        _mark(tmp_path, "default")
        return rows

    monkeypatch.setattr(curator_backup, "available", handoff)
    with pytest.raises(ValueError, match="runs elsewhere"):
        curator_backup.snapshot(owner, _options(), "second")
    assert first.exists() and len(list((local / ".curator_backups").glob("*/skills.tar.gz"))) == 2
