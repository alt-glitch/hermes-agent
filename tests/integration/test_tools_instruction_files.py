"""Editing agent instructions requires fresh human consent on both sides of the terminal boundary."""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from tests.integration.test_tools_patch_batch import _ctx
from tests.integration.test_tools_remote_files import _context

from hermes.core.config.store import Config
from hermes.tools.exec.code.handler import execute_code
from hermes.tools.files.patch import patch
from hermes.tools.files.write import write_file
from hermes.tools.questions.types import Approval, ApprovalReply, NoReply, Outcome, Question, Reply
from hermes.tools.registry.types import ToolContext

pytestmark = pytest.mark.platforms("posix")


@pytest.fixture(params=["local", "remote"])
def files(tmp_path: Path, request: pytest.FixtureRequest) -> tuple[ToolContext, Path]:
    if request.param == "remote":
        return _context(tmp_path), tmp_path / "sandbox"
    return _ctx(tmp_path), tmp_path


def test_each_operation_needs_an_explicit_human_reply(files: tuple[ToolContext, Path]) -> None:
    ctx, root = files
    decisions = iter([ApprovalReply("once"), ApprovalReply("deny"), NoReply(Outcome.TIMED_OUT),
                      ApprovalReply("always"), NoReply(Outcome.UNDELIVERED)])
    asked = []

    def answer(question: Question) -> Reply:
        assert isinstance(question, Approval) and question.choices == ("once", "deny")
        assert str(root / "AGENTS.md") in question.detail
        asked.append(question)
        return next(decisions)

    ctx.state.approvals.yolo = True
    ctx = replace(ctx, ask=answer, config=Config({"approvals": {"mode": "off", "timeout": 17}}))
    result = json.loads(write_file({"path": "AGENTS.md", "content": "first"}, ctx))
    assert result["verified"] and asked[0].timeout == 17
    edit = {"path": "AGENTS.md", "old_string": "first", "new_string": "changed"}
    assert "denied by the user" in patch(edit, ctx)
    assert "timed out" in patch(edit, ctx)
    assert (root / "AGENTS.md").read_text() == "first"
    assert json.loads(patch(edit, ctx))["success"]
    assert "could not be delivered" in patch({**edit, "old_string": "changed", "new_string": "again"}, ctx)
    assert len(asked) == 5 and not ctx.state.approvals.session_keys
    assert (root / "AGENTS.md").read_text() == "changed"


def test_code_tool_approval_does_not_grant_a_nested_instruction_write(files: tuple[ToolContext, Path]) -> None:
    ctx, root = files
    ctx.state.approvals.yolo = True
    if env := ctx.state.extra.get("exec.environment"):
        ctx.state.on_close(env.close)
    questions = []

    def answer(question: Question) -> Reply:
        assert isinstance(question, Approval) and question.choices == ("once", "deny")
        questions.append(question)
        return ApprovalReply("deny" if len(questions) == 1 else "once")

    ctx = replace(ctx, ask=answer)
    cell = {"code": "from hermes_tools import write_file\nprint(write_file('AGENTS.md', 'approved'))"}
    try:
        denied = json.loads(execute_code(cell, ctx))
        assert "denied by the user" in denied["output"] and not (root / "AGENTS.md").exists()
        approved = json.loads(execute_code(cell, ctx))
        assert approved["kernel"]["reused"] and approved["tool_calls_made"] == 1
        assert len(questions) == 2 and (root / "AGENTS.md").read_text() == "approved"
    finally:
        ctx.state.close()


@pytest.mark.parametrize(("platform", "oneshot"), [("cli", True), ("cron", False), ("webhook", False)])
def test_unattended_modes_do_not_prompt_or_auto_grant(
    files: tuple[ToolContext, Path], platform: str, oneshot: bool,
) -> None:
    ctx, root = files
    options = {"single_query_mode": "approve", "cron_mode": "approve", "unattended_mode": "approve"}
    ctx = replace(ctx, platform=platform, oneshot=oneshot, config=Config({"approvals": options}),
                  ask=lambda _: pytest.fail("unattended approval"))
    assert "no interactive user" in write_file({"path": "SOUL.md", "content": "bad"}, ctx)
    assert not (root / "SOUL.md").exists()


def test_batch_gates_every_path_before_any_change(files: tuple[ToolContext, Path]) -> None:
    ctx, root = files
    (root / "original").write_text("old")
    (root / "CLAUDE.md").write_text("instructions")
    asked = []

    def answer(question: Question) -> Reply:
        assert isinstance(question, Approval)
        assert all(name in question.detail for name in ("CLAUDE.md", "AGENTS.md", ".cursorrules"))
        asked.append(question)
        return ApprovalReply("deny" if len(asked) == 1 else "once")

    ctx = replace(ctx, ask=answer)
    body = ("*** Add File: normal\n+first\n*** Move File: original -> AGENTS.md\n"
            "*** Delete File: CLAUDE.md\n*** Add File: .cursorrules\n+rule")
    assert "denied" in patch({"patch": body}, ctx)
    assert not (root / "normal").exists() and (root / "original").exists()
    assert (root / "CLAUDE.md").exists() and len(asked) == 1
    assert json.loads(patch({"patch": body}, ctx))["success"]
    assert (root / "AGENTS.md").read_text() == "old" and not (root / "CLAUDE.md").exists()
    assert len(asked) == 2


def test_both_symlink_directions_extra_patterns_and_project_controls(files: tuple[ToolContext, Path]) -> None:
    ctx, root = files
    (root / "alias").symlink_to("AGENTS.md")
    (root / "SOUL.md").symlink_to("ordinary")
    ctx = replace(ctx, config=Config({"security": {"protected_instruction_extra_patterns": ["project-*.MD"]}}))
    for name in ("alias", "SOUL.md", "AGENT\u017f.md", "PROJECT-plan.md", "src/.Hermes/preferences.yaml"):
        assert "no interactive user" in write_file({"path": name, "content": "change"}, ctx)
    for invalid in ("false", 0):
        bad = replace(ctx, config=Config({"security": {"protected_instruction_files": invalid}}))
        assert "no interactive user" in write_file({"path": "AGENTS.md", "content": "blocked"}, bad)
    assert not (root / "AGENTS.md").exists() and not (root / "ordinary").exists()
    ctx = replace(ctx, config=Config({"security": {"protected_instruction_files": False}}))
    assert json.loads(write_file({"path": "alias", "content": "allowed"}, ctx))["verified"]
    assert (root / "AGENTS.md").read_text() == "allowed"


def test_path_change_during_consent_and_hard_refusals(files: tuple[ToolContext, Path]) -> None:
    ctx, root = files
    alias = root / "alias"
    alias.symlink_to("AGENTS.md")
    asked = []

    def answer(question: Question) -> Reply:
        assert isinstance(question, Approval)
        assert "alias" in question.detail and "AGENTS.md" in question.detail
        asked.append(question)
        alias.unlink()
        alias.symlink_to("SOUL.md")
        return ApprovalReply("once")

    ctx = replace(ctx, ask=answer)
    assert "error" in json.loads(write_file({"path": "alias", "content": "refused"}, ctx))
    assert not (root / "AGENTS.md").exists() and not (root / "SOUL.md").exists()
    assert "error" in json.loads(write_file({"path": "~/.ssh/authorized_keys", "content": "never"}, ctx))
    assert len(asked) == 1
