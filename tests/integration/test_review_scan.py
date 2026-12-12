"""Autonomous writes must not add findings even after approval. Use inert fixture content."""

import json
from pathlib import Path

import pytest
from tests.integration.test_review_skills import _review, _view
from tests.integration.test_tools_skill_manage import _call

from hermes.tools.knowledge.skills import guard, manage


@pytest.mark.parametrize("approval", [False, True])
def test_background_write_and_its_approved_replay_must_run_the_scan(tmp_path: Path, approval: bool) -> None:
    ctx = _review(tmp_path, f"skills:\n  write_approval: {approval}\n  guard_agent_created: false\n")
    operation = {"action": "write_file", "name": "tea", "file_path": "references/sample.bin",
                 "file_content": "a harmless text fixture"}
    result = _call(ctx, operation)
    if approval:
        assert result["staged"]
        path = ctx.home.path / "pending" / "skills" / f"{result['pending_id']}.json"
        ctx.state.reviewed_skills = None
        result = json.loads(manage.replay(json.loads(path.read_text())["payload"], ctx))
    assert not result["success"] and "Security scan" in str(result)
    assert not (ctx.home.path / "skills/tea/references/sample.bin").exists()


def test_background_edit_ignores_unrelated_preexisting_findings(tmp_path: Path) -> None:
    ctx = _review(tmp_path, "skills:\n  guard_agent_created: true\n")
    root = ctx.home.path / "skills" / "tea"
    (root / "example.bin").write_text("data")
    _view(ctx)
    result = _call(ctx, {"action": "patch", "name": "tea", "old_string": "Step one.", "new_string": "First."})
    assert result["success"]
    assert "First." in (root / "SKILL.md").read_text() and (root / "example.bin").read_text() == "data"


@pytest.mark.parametrize("failure", ["before", "after"])
def test_unreadable_scan_leaves_the_original_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                   failure: str) -> None:
    ctx = _review(tmp_path)
    _view(ctx)
    target = ctx.home.path / "skills" / "tea" / "SKILL.md"
    original = target.read_bytes()
    scan = guard.scan_file
    attempts = 0

    def inspect(path: Path, rel: str, *, strict: bool = False, payload: bytes | None = None) -> list[guard.Finding]:
        nonlocal attempts
        attempts += 1
        if attempts == (1 if failure == "before" else 2):
            raise OSError("unreadable")
        return scan(path, rel, strict=strict, payload=payload)

    monkeypatch.setattr(guard, "scan_file", inspect)
    result = _call(ctx, {"action": "patch", "name": "tea", "old_string": "Step one.", "new_string": "First."})
    assert not result["success"] and "Security scan" in str(result)
    assert target.read_bytes() == original


def test_an_interrupted_scan_reverts_before_the_claim_is_released(tmp_path: Path,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _review(tmp_path)
    _view(ctx)
    target = ctx.home.path / "skills" / "tea" / "SKILL.md"
    original = target.read_bytes()

    def interrupt(*args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(guard, "blocked", interrupt)
    with pytest.raises(KeyboardInterrupt):
        manage.skill_manage({"action": "patch", "name": "tea", "old_string": "Step one.", "new_string": "New."}, ctx)
    assert target.read_bytes() == original


def test_an_editor_redirecting_the_folder_during_review_cannot_capture_new_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _review(tmp_path)
    target = ctx.home.path / "skills" / "tea" / "references"
    target.mkdir()
    other = tmp_path / "not-a-skill"
    other.mkdir()

    def redirect(*args: object) -> None:
        target.rename(tmp_path / "prior")
        target.symlink_to(other, target_is_directory=True)

    monkeypatch.setattr(guard, "blocked", redirect)
    result = json.loads(manage.skill_manage({"action": "write_file", "name": "tea",
                                             "file_path": "references/guide/notes.txt", "file_content": "text"}, ctx))
    assert not result["success"] and not any(other.iterdir())
