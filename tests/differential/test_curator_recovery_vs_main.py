"""A CLI operator undoes a skill edit from an existing ledger in each installation."""

import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.integration.test_tools_skill_manage import skill


def test_single_entry_rollback_preserves_the_prior_bytes_and_identifies_the_operator(tmp_path: Path) -> None:
    if not oneshot.available():
        pytest.skip("main's installed CLI is not available")
    before, after = skill("tea"), skill("tea", "Steep four minutes.\n")
    reports = []
    for side, actor in (("main", "agent"), ("ours", "user")):
        root = tmp_path / side
        md = root / "skills" / "tea" / "SKILL.md"
        md.parent.mkdir(parents=True)
        md.write_bytes(after.encode())
        blobs = root / ".curator_backups" / "blobs"
        blobs.mkdir(parents=True)

        def capture(content: str, folder: Path, path: Path) -> list[dict[str, str]]:
            digest = hashlib.sha256(content.encode()).hexdigest()
            (folder / digest).write_bytes(content.encode())
            return [{"path": str(path), "sha256": digest}]

        original, edited = capture(before, blobs, md), capture(after, blobs, md)
        row = {"id": "000000000001", "ts": "2026-01-01T00:00:00+00:00", "action": "patch", "actor": "agent",
               "skill": "tea", "before": original, "after": edited, "evidence": {}}
        log = root / "skills" / ".curator_ledger.jsonl"
        log.write_text(json.dumps(row) + "\n")
        env = dict(os.environ, HOME=str(root), BENCH_HOME=str(root), BENCH_CWD=str(root), HERMES_HOME=str(root),
                   HERMES_NO_UPDATE_CHECK="1", NO_COLOR="1", TERM="dumb", TZ="UTC")
        argv = ([str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main"
                else [sys.executable, "-I", "-m", "hermes.cli"])
        result = subprocess.run([*argv, "curator", "rollback", row["id"], "--yes"], env=env, cwd=root, text=True,
                                capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        assert result.returncode == 0 and not result.stderr
        assert md.read_bytes() == before.encode()
        prior, safety, undo = map(json.loads, log.read_text().splitlines())
        assert prior == row
        assert safety["id"] in result.stdout and undo["id"] != safety["id"]
        for entry in (safety, undo):
            assert re.fullmatch(r"[0-9a-f]{12}", entry["id"])
            assert datetime.fromisoformat(entry["ts"]).tzinfo
            assert entry["actor"] == actor and entry["skill"] == "tea" and entry["before"] == edited
        assert safety["action"] == "pre-rollback" and safety["after"] == edited
        assert safety["evidence"] == {"rollback_target": row["id"]}
        assert undo["action"] == "rollback" and undo["after"] == original
        assert undo["evidence"] == {"rollback_target": row["id"], "restored": 1, "removed": 0}
        reports.append(result.stdout.replace(safety["id"], "<safety>"))
    assert reports[0] == reports[1]


def _curator(root: Path, side: str, *args: str) -> str:
    env = dict(os.environ, HOME=str(root), BENCH_HOME=str(root), BENCH_CWD=str(root), HERMES_HOME=str(root),
               HERMES_NO_UPDATE_CHECK="1", NO_COLOR="1", TERM="dumb", TZ="UTC")
    argv = ([str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main"
            else [sys.executable, "-I", "-m", "hermes.cli"])
    result = subprocess.run([*argv, "curator", *args], env=env, cwd=root, text=True, capture_output=True,
                            stdin=subprocess.DEVNULL, timeout=60)
    assert result.returncode == 0 and not result.stderr, (result.returncode, result.stdout, result.stderr)
    return result.stdout


@pytest.mark.parametrize("logging", [True, False])
def test_purge_honors_the_ledger_preference_and_reports_whether_it_saved_a_copy(tmp_path: Path,
                                                                             logging: bool) -> None:
    if not oneshot.available():
        pytest.skip("main's installed CLI is not available")
    for side in ("main", "ours"):
        root = tmp_path / side
        archive = root / "skills" / ".archive" / "tea"
        archive.mkdir(parents=True)
        files = {"SKILL.md": skill("tea").encode(), "notes": b"support"}
        for name, content in files.items():
            (archive / name).write_bytes(content)
        os.utime(archive, (1000, 1000))
        (root / "config.yaml").write_text(f"skills:\n  ledger: {str(logging).lower()}\n")
        preview = "Archived skills older than 7d:\n  tea\n"
        assert _curator(root, side, "purge", "--days", "7", "--dry-run") == preview + "(dry run — nothing deleted)\n"
        assert archive.exists()
        output = _curator(root, side, "purge", "--days", "7", "-y")
        assert not archive.exists()
        log = root / "skills" / ".curator_ledger.jsonl"
        if logging or side == "main":
            assert output == preview + "curator: purged 1 archived skill(s). Ledger entries recorded.\n"
        else:
            assert output == (preview + "Warning: skills.ledger is disabled. No recovery copy will be saved.\n"
                              "curator: purged 1 archived skill(s). No ledger entries recorded.\n")
        if logging:
            row, = map(json.loads, log.read_text().splitlines())
            assert row["action"] == "purge" and row["actor"] == "user" and row["skill"] == "tea"
            assert row["evidence"] == {"ttl_days": 7} and row["after"] == []
            assert row["before"] == [{"path": str(archive / name), "sha256": hashlib.sha256(data).hexdigest()}
                                     for name, data in files.items()]
            for data in files.values():
                assert (root / ".curator_backups" / "blobs" / hashlib.sha256(data).hexdigest()).read_bytes() == data
        else:
            assert not log.exists() and not (root / ".curator_backups" / "blobs").exists()


def test_historical_undo_recovers_missing_support_files_and_keeps_newer_notes(tmp_path: Path) -> None:
    if not oneshot.available():
        pytest.skip("main's installed CLI is not available")
    for side in ("main", "ours"):
        root = tmp_path / side
        package = root / "skills" / "tea"
        package.mkdir(parents=True)
        md, notes, guide = package / "SKILL.md", package / "notes", package / "guide"
        md.write_bytes(skill("tea").encode())
        notes.write_bytes(b"older")
        guide.write_bytes(b"saved")
        _curator(root, side, "backup")
        md.unlink()
        guide.unlink()
        notes.write_bytes(b"newer")
        content = skill("tea", "Edited after backup.\n").encode()
        digest = hashlib.sha256(content).hexdigest()
        blobs = root / ".curator_backups" / "blobs"
        blobs.mkdir(parents=True, exist_ok=True)
        (blobs / digest).write_bytes(content)
        row = {"id": "000000000001", "ts": "2026-01-01T00:00:00+00:00", "action": "delete",
               "actor": "agent", "skill": "tea", "before": [{"path": str(md), "sha256": digest}], "after": [],
               "evidence": {}}
        log = root / "skills" / ".curator_ledger.jsonl"
        log.write_text(json.dumps(row) + "\n")
        output = _curator(root, side, "rollback", "000000000001", "-y")
        assert md.read_bytes() == content and guide.read_bytes() == b"saved"
        assert notes.read_bytes() == (b"older" if side == "main" else b"newer")
        assert ("3 file(s) restored" if side == "main" else "2 file(s) restored") in output
