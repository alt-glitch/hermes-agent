"""Real skill changes through the tool, then operator audit and undo through the CLI."""

import hashlib
import json
import os
from pathlib import Path

import pytest
from tests.integration.test_curator_snapshots import command
from tests.integration.test_tools_skill_manage import _call, _ctx, skill


def changed(tmp_path: Path) -> tuple[Path, Path, Path]:
    ctx = _ctx(tmp_path)
    assert _call(ctx, {"action": "create", "name": "tea", "content": skill("tea")})["success"]
    assert _call(ctx, {"action": "patch", "name": "tea", "old_string": "Step one.", "new_string": "Infuse."})["success"]
    root = ctx.home.path
    return root, root / "skills" / "tea" / "SKILL.md", root / "skills" / ".curator_ledger.jsonl"


def rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_an_operator_can_review_undo_and_repeat_one_change(tmp_path: Path) -> None:
    root, md, log = changed(tmp_path)
    create, patch = rows(log)
    one = command(root, "ledger", "--limit", "1", "--skill", "tea")
    assert patch["id"] in one and create["id"] not in one
    assert "ledger is empty" in command(root, "ledger", "--skill", "coffee")
    md.write_text(skill("tea", "A newer edit.\n"))
    extra = md.parent / "keep"
    extra.write_text("unrelated")
    assert "before-state" in command(root, "rollback", patch["id"], code=1)
    assert rows(log) == [create, patch]
    result = command(root, "rollback", patch["id"], "--yes")
    assert md.read_text() == skill("tea") and extra.read_text() == "unrelated"
    before, undo = rows(log)[-2:]
    assert before["action"] == "pre-rollback" and before["before"] == before["after"] and len(before["before"]) == 1
    assert before["id"] in result and "1 file(s) restored, 0 removed" in result
    assert undo["action"] == "rollback" and undo["evidence"]["rollback_target"] == patch["id"]
    command(root, "rollback", undo["id"], "--yes")
    assert md.read_text() == skill("tea", "A newer edit.\n") and extra.read_text() == "unrelated"


@pytest.mark.parametrize("bad", ["linked", "outside", "inside-secret", "missing", "corrupt", "disabled", "malformed"])
def test_recovery_rejects_untrusted_targets_or_incomplete_undo(tmp_path: Path, bad: str) -> None:
    root, md, log = changed(tmp_path)
    records = rows(log)
    patch = records[-1]
    secret = root / ".env"
    secret.write_text("keep")
    before = patch["before"][0]
    blob = root / ".curator_backups" / "blobs" / before["sha256"]
    if bad == "missing":
        blob.unlink()
    elif bad == "corrupt":
        blob.write_text("different bytes")
    elif bad == "disabled":
        (root / "config.yaml").write_text("skills:\n  ledger: false\n")
    elif bad == "linked":
        md.unlink()
        md.symlink_to(secret)
    elif bad == "outside":
        before["path"] = str(tmp_path / "outside")
    elif bad == "inside-secret":
        before["path"] = str(secret)
    elif bad == "malformed":
        before["sha256"] = "../../.env"
    log.write_text("".join(json.dumps(row) + "\n" for row in records))
    initial = md.read_bytes()
    assert "rollback failed" in command(root, "rollback", patch["id"], "--yes", code=1)
    assert secret.read_text() == "keep" and not (tmp_path / "outside").exists()
    assert md.read_bytes() == initial and rows(log) == records


def test_compaction_preserves_safety_rows_and_retains_blobs_on_malformed_input(tmp_path: Path) -> None:
    root, md, log = changed(tmp_path)
    create, patch = rows(log)
    safety = {**patch, "id": "safe", "action": "pre-rollback", "after": patch["before"]}
    duplicate = {**patch, "id": "same", "after": patch["before"]}
    old = root / ".curator_backups" / "blobs" / hashlib.sha256(b"unreferenced").hexdigest()
    old.write_bytes(b"unreferenced")
    os.utime(old, (1000, 1000))
    fresh = old.parent / hashlib.sha256(b"uncommitted").hexdigest()
    fresh.write_bytes(b"uncommitted")
    with log.open("a") as stream:
        stream.write(json.dumps(safety) + "\n" + json.dumps(duplicate) + "\ninvalid row\n")
    assert "0 unreferenced" in command(root, "ledger", "--compact")
    assert log.read_text().endswith("\ninvalid row\n") and old.exists()
    log.write_text(log.read_text().removesuffix("invalid row\n"))
    assert "1 unreferenced" in command(root, "ledger", "--compact")
    assert not old.exists() and fresh.exists()
    assert rows(log) == [create, patch, safety, {**duplicate, "before": [], "after": []}]
    assert md.read_text() == skill("tea", "Infuse.\n")


def test_append_after_a_partial_record_keeps_the_undo_entry_separate(tmp_path: Path) -> None:
    root, md, log = changed(tmp_path)
    key = rows(log)[-1]["id"]
    with log.open("ab") as stream:
        stream.write(b'{"unfinished":')
    output = command(root, "rollback", key, "--yes")
    assert md.read_text() == skill("tea")
    raw = log.read_bytes().splitlines()
    assert raw[2] == b'{"unfinished":'
    saved = json.loads(raw[3])
    assert saved["action"] == "pre-rollback" and saved["id"] in output
