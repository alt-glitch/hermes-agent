"""A memory grant covers only the change and complete entries the operator saw."""

import json
import uuid
from dataclasses import replace
from pathlib import Path

import pytest
from tests.integration.test_core_tools_memory import _ctx
from tests.integration.test_rpc_settings import Client
from tests.integration.test_write_approval import command

from hermes.tools.knowledge.memory.handler import memory
from hermes.tools.questions.types import Approval, ApprovalReply, NoReply, Outcome, Question, Reply

_ENABLED = "memory:\n  write_approval: true\n"
_LINE = "For meals, serve green tea."
_PATCH = {"target": "user", "action": "patch", "old_text": "green tea", "content": "coffee"}


def _user(home: Path) -> Path:
    path = home / "memories/USER.md"
    path.parent.mkdir()
    path.write_text(_LINE)
    return path


@pytest.mark.parametrize("decision", ["once", "deny", "timeout", "stale"])
def test_inline_review_binds_the_actual_entry_until_the_user_answers(tmp_path: Path, decision: str) -> None:
    ctx = _ctx(tmp_path, _ENABLED)
    path = _user(tmp_path)
    asked: list[Approval] = []

    def answer(question: Question) -> Reply:
        assert isinstance(question, Approval)
        assert question.choices == ("once", "deny")
        assert _LINE in question.detail and "coffee" in question.detail
        asked.append(question)
        if decision == "stale":
            path.write_text("Now avoid green tea.")
        if decision == "timeout":
            return NoReply(Outcome.TIMED_OUT)
        return ApprovalReply("deny" if decision == "deny" else "once")

    ctx.state.approvals.yolo = True
    result = json.loads(memory(_PATCH, replace(ctx, ask=answer)))
    assert len(asked) == 1
    if decision == "once":
        assert result["success"] and path.read_text() == "For meals, serve coffee."
    elif decision == "stale":
        assert not result["success"] and path.read_text() == "Now avoid green tea."
    elif decision == "timeout":
        assert result["staged"] and path.read_text() == _LINE
    else:
        assert not result["success"] and not result.get("staged") and path.read_text() == _LINE


def test_staging_and_approving_an_ordered_memory_batch(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, _ENABLED)
    path = _user(tmp_path)
    actions = [_PATCH, {"action": "remove", "old_text": "coffee"}, {"action": "add", "content": "Use water."}]
    result = json.loads(memory({"target": "user", "operations": actions}, ctx))
    assert result["staged"] and path.read_text() == _LINE
    key = result["pending_id"]
    client = Client(tmp_path)
    try:
        rows = command(client, "/memory pending")
        assert key in rows and _LINE in rows and "For meals, serve coffee." in rows
        assert "Use water." in rows
        report = command(client, "/memory approve all")
        assert "Approved 1 memory write" in report and _LINE in report and "For meals, serve coffee." in report
        assert path.read_text() == "Use water."
        assert key not in command(client, "/memory pending")
    finally:
        client.close()


@pytest.mark.parametrize("replacement", ["changed", "legacy", "disabled"])
def test_destructive_proposal_never_replays_against_the_wrong_entry(tmp_path: Path, replacement: str) -> None:
    ctx = _ctx(tmp_path, _ENABLED)
    path = _user(tmp_path)
    result = json.loads(memory({"target": "user", "action": "remove", "old_text": "green tea"}, ctx))
    assert result["staged"] and path.read_text() == _LINE
    key = result["pending_id"]
    proposal = tmp_path / f"pending/memory/{key}.json"
    data = json.loads(proposal.read_text())
    assert data["payload"]["matched_entry"] == _LINE
    if replacement == "changed":
        path.write_text("Now avoid green tea.")
    elif replacement == "legacy":
        del data["payload"]["matched_entry"]
        proposal.write_text(json.dumps(data))
    else:
        (tmp_path / "config.yaml").write_text(_ENABLED + "  user_profile_enabled: false\n")
    before = path.read_bytes()
    client = Client(tmp_path)
    try:
        report = command(client, f"/memory approve {key}")
        assert "Approved 0" in report and "Failed:" in report
        assert path.read_bytes() == before and proposal.exists()
        assert "Rejected" in command(client, f"/memory reject {key}")
        assert not proposal.exists()
    finally:
        client.close()


@pytest.mark.parametrize("shape", ["batch", "single"])
def test_legacy_whole_entry_replacement_requires_the_pinned_entry_and_reports_loss(tmp_path: Path, shape: str) -> None:
    _ctx(tmp_path, _ENABLED)
    path = _user(tmp_path)
    saved = tmp_path / "pending/memory/aa00bb11.json"
    saved.parent.mkdir(parents=True)
    operation = {"action": "replace", "old_text": "green tea", "content": "Water only.", "matched_entry": _LINE}
    payload = {"action": "batch", "operations": [operation]} if shape == "batch" else operation
    record = {"id": saved.stem, "subsystem": "memory", "origin": "background_review", "created_at": 1,
              "summary": "Change preference", "payload": {**payload, "target": "user"}}
    saved.write_text(json.dumps(record))
    client = Client(tmp_path)
    try:
        answer = command(client, "/memory approve all")
        assert "Approved 1" in answer and "Overwrote entire entry" in answer and _LINE in answer
        assert path.read_text() == "Water only." and not saved.exists()
    finally:
        client.close()


def test_user_can_disable_the_destination_while_the_inline_prompt_is_open(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, _ENABLED)
    path = _user(tmp_path)

    def answer(question: Question) -> Reply:
        (tmp_path / "config.yaml").write_text(_ENABLED + "  user_profile_enabled: false\n")
        return ApprovalReply("once")

    result = json.loads(memory(_PATCH, replace(ctx, ask=answer)))
    assert not result["success"] and path.read_text() == _LINE


def test_interrupted_review_remains_visible_but_is_not_automatically_retried(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, _ENABLED)
    path = _user(tmp_path)
    key = json.loads(memory(_PATCH, ctx))["pending_id"]
    proposal = tmp_path / f"pending/memory/{key}.json"
    interrupted = proposal.with_suffix(".applying")
    proposal.rename(interrupted)
    client = Client(tmp_path)
    try:
        report = command(client, "/memory pending")
        assert f"{key}.applying" in report and "interrupted" in report.lower()
        command(client, "/memory approve all")
        assert interrupted.exists() and path.read_text() == _LINE
        interrupted.rename(proposal)
        assert "Approved 1" in command(client, "/memory approve all")
        assert path.read_text() == "For meals, serve coffee."
    finally:
        client.close()


def test_a_new_proposal_preserves_the_identifier_of_an_interrupted_review(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _ctx(tmp_path, _ENABLED)
    path = _user(tmp_path)
    claim = tmp_path / "pending/memory/11111111.applying"
    claim.parent.mkdir(parents=True)
    claim.write_text("interrupted")
    ids = iter([uuid.UUID("1" * 32), uuid.UUID("2" * 32)])
    monkeypatch.setattr(uuid, "uuid4", lambda: next(ids))
    result = json.loads(memory(_PATCH, ctx))
    assert result["pending_id"] == "22222222"
    assert claim.read_text() == "interrupted" and not claim.with_suffix(".json").exists()
    assert path.read_text() == _LINE
