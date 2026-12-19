"""Ordinary profile-local curator commands through the installed CLI parser."""

import json
import os
import subprocess
import sys
from pathlib import Path


def test_curator_declared_management_and_recovery(tmp_path: Path) -> None:
    def run(*args: str, code: int = 0) -> str:
        result = subprocess.run([sys.executable, "-I", "-m", "hermes.cli", "curator", *args],
                                env={**os.environ, "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path)},
                                cwd=tmp_path, capture_output=True, text=True)
        assert result.returncode == code, (args, result.stderr, result.stdout)
        return result.stdout + result.stderr

    root = tmp_path / "skills"
    source = root / "notes"
    source.mkdir(parents=True)
    text = "---\nname: notes\ndescription: synthetic fixture\n---\nBody."
    (source / "SKILL.md").write_text(text)
    usage = root / ".usage.json"
    initial = json.dumps({"notes": {"created_at": "2020-07-08T00:00:00Z", "use_count": 3, "view_count": 1}})
    usage.write_text(initial)
    assert "notes" in run("list-unmanaged")
    assert "notes" in run("adopt", "--all-unmanaged", "--dry-run")
    assert "missing" in run("lock", "missing", code=1)
    assert usage.read_text() == initial
    run("adopt", "notes")
    report = json.loads(run("usage", "--json", "--provenance", "agent"))
    assert report[0]["name"] == "notes" and report[0]["activity_count"] == 4
    assert report[0]["created_by"] == "agent"
    state = root / ".curator_state"
    assert "1 archived" in run("run", "--dry-run")
    assert not state.exists() and (source / "SKILL.md").read_text() == text
    run("lock", "notes")
    # A lock stops the agent and the curator, not the person: main archives and restores a locked skill by hand.
    assert "archived to" in run("archive", "notes")
    assert "restored to" in run("restore", "notes")
    run("unlock", "notes")
    run("pin", "notes")
    assert "pinned" in run("archive", "notes", code=1)
    assert "0 archived" in run("run")
    run("unpin", "notes")
    assert "notes" in run("prune", "--dry-run")
    run("archive", "notes")
    assert "notes" in run("list-archived")
    assert not source.exists()
    run("restore", "notes")
    assert (source / "SKILL.md").read_text() == text
    assert json.loads(usage.read_text())["notes"]["state"] == "active"
    ledger = [json.loads(line) for line in (root / ".curator_ledger.jsonl").read_text().splitlines()]
    assert [(entry["action"], entry["actor"]) for entry in ledger] == [("archive", "user"), ("restore", "user")] * 2
    run("pause")
    assert run("status").startswith("curator: PAUSED\n")
    run("resume")
    assert run("status").startswith("curator: ENABLED\n")
