"""Whole-profile skill rollback restores the chosen library without rolling back job execution."""

import io
import json
import tarfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from tests.integration.test_curator_snapshots import _options, command, fixture
from tests.integration.test_tools_skill_manage import _ctx, skill

from hermes.core.config.store import Config
from hermes.core.fs import FileLock
from hermes.core.home import Home, ProfileId
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.knowledge.skills import SkillSettings, curator_backup, curator_restore, edits, manage, writes


def test_rollback_is_itself_undoable_and_only_restores_matching_job_links(tmp_path: Path) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    cron = tmp_path / "cron" / "jobs.json"
    cron.write_text(json.dumps({"jobs": [{"id": "brew", "skills": ["tea"], "skill": "tea", "last": "then"},
                                       {"id": "gone", "skill": "tea"}]}))
    md = local / "tea" / "SKILL.md"
    chosen = curator_backup.snapshot(owner, _options(), "chosen")
    updated = skill("tea", "New instructions.\n")
    md.write_text(updated)
    (local / "tea" / "new-note").write_text("only after snapshot")
    (local / ".archive" / "never-delete").write_text("kept")
    (local / "tea" / ".git" / "ignored").write_text("still here")
    ledger = local / ".curator_ledger.jsonl"
    ledger.write_text("newer ledger")
    live = [{"id": "brew", "skill": "coffee", "last": "new", "enabled": False}, {"id": "new", "skill": "later"}]
    cron.write_text(json.dumps({"jobs": live, "extra": 7}))
    output = command(tmp_path, "rollback", "--id", chosen.name, "-y")
    assert f"restored from snapshot {chosen.name}" in output
    assert "1 job(s) had skill links restored" in output and "1 backed-up job(s) no longer exist" in output
    assert md.read_text() == skill("tea") and not (local / "tea" / "new-note").exists()
    assert (local / "tea" / ".git" / "ignored").read_text() == "still here"
    assert ledger.read_text() == "newer ledger" and (local / ".archive" / "never-delete").read_text() == "kept"
    synced = json.loads(cron.read_bytes())
    assert synced["jobs"] == [{**live[0], "skills": ["tea"], "skill": "tea"}, live[1]] and synced["extra"] == 7
    undo = curator_backup.available(owner)[0]
    assert undo.reason == f"pre-rollback to {chosen.name}" and chosen.exists()
    command(tmp_path, "rollback", "--id", undo.path.name, "-y")
    assert md.read_text() == updated and (local / "tea" / "new-note").read_text() == "only after snapshot"
    assert json.loads(cron.read_bytes())["jobs"] == live


def test_restore_requires_consent_and_does_not_skip_a_disabled_safety_snapshot(tmp_path: Path) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    chosen = curator_backup.snapshot(owner, _options(), "chosen")
    md = local / "tea" / "SKILL.md"
    md.write_text("keep")
    assert "Proceed?" in command(tmp_path, "rollback", code=1)
    assert md.read_text() == "keep"
    (tmp_path / "config.yaml").write_text("curator:\n  backup:\n    enabled: false\n")
    assert "safety snapshot" in command(tmp_path, "rollback", "-y", code=1)
    assert md.read_text() == "keep"
    assert [row.path for row in curator_backup.available(owner)] == [chosen]


@pytest.mark.parametrize("name,link", [("../outside", ""), ("C:/outside", ""), (".archive/overwrite", ""),
                                        (".curator_ledger.jsonl", ""), ("tea/link", "../../outside"),
                                        ("tea/link", "nowhere"), ("tea/link", "../.archive/ignored")])
def test_restore_rejects_unsafe_members_without_changing_live_files(tmp_path: Path, name: str, link: str) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    chosen = curator_backup.snapshot(owner, _options(), "chosen")
    archive = chosen / "skills.tar.gz"
    with tarfile.open(archive, "w:gz") as tf:
        member = tarfile.TarInfo("partial")
        member.size = 4
        tf.addfile(member, io.BytesIO(b"test"))
        member = tarfile.TarInfo(name)
        if link:
            member.type = tarfile.SYMTYPE
            member.linkname = link
        tf.addfile(member)
    manifest = chosen / "manifest.json"
    data = json.loads(manifest.read_bytes())
    data["archive_bytes"] = archive.stat().st_size
    manifest.write_text(json.dumps(data))
    assert "rollback failed" in command(tmp_path, "rollback", "-y", code=1)
    assert not (local / "partial").exists() and not (tmp_path / "outside").exists()
    assert not (local / ".archive" / "overwrite").exists()
    assert (local / ".curator_ledger.jsonl").read_text() == '{"id":"old"}\n'
    assert (local / "tea" / "SKILL.md").read_text() == skill("tea")


def test_interruption_immediately_after_a_rename_restores_the_old_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    curator_backup.snapshot(owner, _options(), "target")
    target = curator_backup.available(owner)[0]
    md = local / "tea" / "SKILL.md"
    md.write_text("latest")
    real = curator_restore._move

    def interrupt(source: Path, destination: Path) -> None:
        real(source, destination)
        if source == md:
            raise KeyboardInterrupt

    monkeypatch.setattr(curator_restore, "_move", interrupt)
    with pytest.raises(KeyboardInterrupt):
        curator_restore.restore(Home.at(tmp_path), owner, _options(), target)
    assert md.read_text() == "latest"
    assert (local / ".usage.json").read_text() == '{"tea":{"pinned":true}}'


def test_changed_snapshot_cannot_replace_the_confirmed_one(tmp_path: Path) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    curator_backup.snapshot(owner, _options(), "target")
    target = curator_backup.available(owner)[0]
    md = local / "tea" / "SKILL.md"
    md.write_text("latest")
    f = target.path / "skills.tar.gz"
    replacement = tmp_path / "replacement"
    replacement.write_bytes(f.read_bytes())
    replacement.replace(f)
    with pytest.raises(ValueError, match="changed"):
        curator_restore.restore(Home.at(tmp_path), owner, _options(), target)
    assert md.read_text() == "latest"


def test_the_safety_snapshot_waits_for_a_peer_editing_a_shared_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    local = fixture(tmp_path)
    owner = ProfileOwner.bind(tmp_path)
    curator_backup.snapshot(owner, _options(), "target")
    target = curator_backup.available(owner)[0]
    peer = Home.of(tmp_path, ProfileId.parse("peer"))
    peer.path.mkdir(parents=True)
    (peer.mkdir("skills") / "tea").symlink_to(local / "tea", target_is_directory=True)
    settings = SkillSettings.parse(peer, Config({}), {})
    shared = edits.Skills(settings, peer.root, peer.profile.name, scan=False)
    assert shared.find("tea") == settings.local / "tea"
    waiting = threading.Event()
    real = FileLock.acquire

    def observe(lock: FileLock) -> None:
        if Path(lock.path).parent.name == "targets":
            waiting.set()
        real(lock)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with writes.locked(shared, ["tea"]):
            monkeypatch.setattr(FileLock, "acquire", observe)
            task = pool.submit(curator_restore.restore, Home.at(tmp_path), owner, _options(), target)
            assert waiting.wait(10)
            (settings.local / "tea" / "SKILL.md").write_text("peer edit")
        assert "restored" in task.result(timeout=10)
    undo = curator_backup.available(owner)[0]
    with tarfile.open(undo.path / "skills.tar.gz") as tf:
        entry = tf.extractfile("tea/SKILL.md")
        assert entry and entry.read() == b"peer edit"
    assert (local / "tea" / "SKILL.md").read_text() == skill("tea")


def test_a_waiting_foreground_writer_honors_a_new_lock_after_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _ctx(tmp_path)
    local = fixture(ctx.home.path)
    real = FileLock.acquire

    def waiting(lock: FileLock) -> None:
        if Path(lock.path).name == "skills.lock":
            (local / ".usage.json").write_text('{"tea":{"locked":true}}')
        real(lock)

    monkeypatch.setattr(FileLock, "acquire", waiting)
    result = json.loads(manage.skill_manage({"action": "patch", "name": "tea",
                                             "old_string": "Step one.", "new_string": "Step two."}, ctx))
    assert not result["success"] and result["_locked"]
    assert (local / "tea" / "SKILL.md").read_text() == skill("tea")
