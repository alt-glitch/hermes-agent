"""Archive purges require an explicit retention period and remain recoverable from their own ledger."""

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.integration.test_curator_ledger import rows
from tests.integration.test_curator_snapshots import _options, command
from tests.integration.test_profile_ownership import _mark
from tests.integration.test_tools_skill_manage import skill

from hermes.cli.argv import scan
from hermes.cli.commands import curator
from hermes.cli.context import Context
from hermes.core import fs
from hermes.core.home import Home
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.knowledge.skills import curator_backup, curator_purge, records


def _archived(root: Path) -> Path:
    archive = root / "skills" / ".archive" / "tea"
    archive.mkdir(parents=True)
    (archive / "SKILL.md").write_text(skill("tea"))
    (archive / "notes").write_text("tea details")
    os.utime(archive, (1000, 1000))
    return archive


def test_purge_requires_an_explicit_duration_and_confirmation(tmp_path: Path) -> None:
    tea = _archived(tmp_path)
    assert "purge disabled" in command(tmp_path, "purge", code=1)
    preview = command(tmp_path, "purge", "--days", "14", "--dry-run")
    assert "  tea\n" in preview and "nothing deleted" in preview
    assert "Permanently delete" in command(tmp_path, "purge", "--days", "14", code=1)
    assert tea.exists() and not (tmp_path / "skills" / ".curator_ledger.jsonl").exists()
    output = command(tmp_path, "purge", "--days", "14", "-y")
    assert "purged 1 archived skill(s)" in output and not tea.exists()
    record, = rows(tmp_path / "skills" / ".curator_ledger.jsonl")
    assert record["actor"] == "user" and record["action"] == "purge" and record["evidence"] == {"ttl_days": 14}
    assert len(record["before"]) == 2 and not record["after"]
    command(tmp_path, "rollback", record["id"], "-y")
    assert (tea / "SKILL.md").read_text() == skill("tea") and (tea / "notes").read_text() == "tea details"
    assert not (tmp_path / "skills" / "tea").exists()


def test_newer_of_directory_and_record_protects_recent_archives(tmp_path: Path) -> None:
    tea = _archived(tmp_path)
    usage = tmp_path / "skills" / ".usage.json"
    (tmp_path / "config.yaml").write_text("curator:\n  archive_ttl_days: 7\n")
    usage.write_text(json.dumps({"tea": {"state": "archived", "archived_at": datetime.now(UTC).isoformat()}}))
    assert "no archived skills older than 7d" in command(tmp_path, "purge", "--yes")
    usage.write_text(json.dumps({"tea": {"state": "archived", "archived_at": "2020-01-01T00:00:00Z"}}))
    os.utime(tea, (time.time(), time.time()))
    assert "no archived skills older than 7d" in command(tmp_path, "purge", "--yes")
    assert tea.exists()


def test_a_historical_delete_recovers_missing_files_from_the_latest_snapshot(tmp_path: Path) -> None:
    local = tmp_path / "skills"
    live = local / "tea"
    live.mkdir(parents=True)
    md = live / "SKILL.md"
    md.write_text(skill("tea", "Snapshot instructions\n"))
    note = live / "notes"
    note.write_text("saved support file")
    curator_backup.snapshot(ProfileOwner.bind(tmp_path), _options(), "before delete")
    md.write_text(skill("tea", "Newer instructions\n"))
    note.unlink()
    command(tmp_path, "archive", "tea")
    ledger = local / ".curator_ledger.jsonl"
    entry, = rows(ledger)
    assert entry["action"] == "archive" and len(entry["before"]) == 1
    result = command(tmp_path, "rollback", entry["id"], "--yes")
    assert "2 file(s) restored" in result
    assert note.read_text() == "saved support file" and md.read_text() == skill("tea", "Newer instructions\n")


def test_no_ledger_is_an_explicit_loss_of_recovery(tmp_path: Path) -> None:
    tea = _archived(tmp_path)
    (tmp_path / "config.yaml").write_text("skills:\n  ledger: false\n")
    assert "No recovery copy" in command(tmp_path, "purge", "--days", "7", code=1)
    assert tea.exists()
    assert "No ledger entries" in command(tmp_path, "purge", "--days", "7", "-y")
    assert not tea.exists()
    assert not (tmp_path / ".curator_backups").exists()
    assert not (tmp_path / "skills" / ".curator_ledger.jsonl").exists()


@pytest.mark.parametrize("change", ["edit", "newer", "replace", "remote"])
def test_stale_purge_consent_leaves_the_archive_intact(tmp_path: Path, change: str) -> None:
    tea = _archived(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    approved = curator_purge.eligible(owner, 7)
    assert [item.path for item in approved] == [tea]
    match change:
        case "edit":
            (tea / "notes").write_text("edited after preview")
        case "newer":
            os.utime(tea)
        case "replace":
            tea.rename(tmp_path / "moved")
            _archived(tmp_path)
        case "remote":
            _mark(tmp_path, "default")
    with pytest.raises(ValueError):
        curator_purge.purge(Home.at(tmp_path), owner, 7, approved, ledger=True)
    assert (tea / "notes").read_text() == ("edited after preview" if change == "edit" else "tea details")
    assert not (tmp_path / "skills" / ".curator_ledger.jsonl").exists()


@pytest.mark.parametrize("link", ["soft", "hard"])
def test_linked_content_must_not_enter_the_ledger(tmp_path: Path, link: str) -> None:
    tea = _archived(tmp_path)
    other = tmp_path / "elsewhere"
    other.write_text("not a skill file")
    if link == "soft":
        (tea / "link").symlink_to(other)
    else:
        (tea / "link").hardlink_to(other)
    os.utime(tea, (1000, 1000))
    with pytest.raises(ValueError, match=r"linked|shared"):
        curator_purge.eligible(ProfileOwner.bind(tmp_path), 7)
    assert other.read_text() == "not a skill file"
    assert not (tmp_path / ".curator_backups").exists()


@pytest.mark.parametrize("failure", ["ledger", "interrupt"])
def test_failed_publication_preserves_the_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 failure: str) -> None:
    tea = _archived(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    approved = curator_purge.eligible(owner, 7)
    rename = fs.rename_exclusive

    def interrupt(source: Path, dest: Path) -> None:
        rename(source, dest)
        if source == tea:
            raise KeyboardInterrupt

    def write(*args: object, **kwargs: object) -> None:
        assert kwargs.get("durable")
        raise OSError("disk full")

    if failure == "interrupt":
        monkeypatch.setattr(fs, "rename_exclusive", interrupt)
    else:
        monkeypatch.setattr(records, "append_ledger", write)
    with pytest.raises(KeyboardInterrupt if failure == "interrupt" else OSError):
        curator_purge.purge(Home.at(tmp_path), owner, 7, approved, ledger=True)
    assert (tea / "SKILL.md").read_text() == skill("tea") and (tea / "notes").read_text() == "tea details"
    assert not (tmp_path / "skills" / ".curator_ledger.jsonl").exists()


@pytest.mark.parametrize("change", ["curator:\n  archive_ttl_days: 0\n", "skills:\n  ledger: false\n"])
def test_settings_changed_during_confirmation_require_a_new_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                  change: str) -> None:
    tea = _archived(tmp_path)
    config = tmp_path / "config.yaml"
    config.write_text("curator:\n  archive_ttl_days: 7\n")

    def confirm(question: str) -> bool:
        assert "Permanently delete" in question
        config.write_text(change if "curator" in change else config.read_text() + change)
        return True

    monkeypatch.setattr(curator, "_confirm", confirm)
    args = SimpleNamespace(curator_command="purge", days=None, dry_run=False, yes=False)
    ctx = Context(scan(["curator", "purge"]), Home.at(tmp_path), {}, args)
    assert curator.main(ctx) == 1
    assert tea.is_dir() and not (tmp_path / ".curator_backups").exists()


def test_an_interruption_during_deletion_keeps_the_original_files_recoverable(tmp_path: Path,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    tea = _archived(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    approved = curator_purge.eligible(owner, 7)
    unlink = Path.unlink

    def interrupt(path: Path, *, missing_ok: bool = False) -> None:
        unlink(path, missing_ok=missing_ok)
        if path.name == "notes":
            raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", interrupt)
        with pytest.raises(KeyboardInterrupt):
            curator_purge.purge(Home.at(tmp_path), owner, 7, approved, ledger=True)
    entry, = rows(tmp_path / "skills" / ".curator_ledger.jsonl")
    assert (tea / "SKILL.md").exists() and not (tea / "notes").exists()
    command(tmp_path, "rollback", entry["id"], "-y")
    assert (tea / "SKILL.md").read_text() == skill("tea") and (tea / "notes").read_text() == "tea details"
