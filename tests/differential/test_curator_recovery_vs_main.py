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
