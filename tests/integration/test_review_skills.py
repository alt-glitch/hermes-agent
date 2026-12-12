"""An autonomous skill review cannot exercise the user's full editing authority."""

import hashlib
import json
import threading
import time
from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider
from tests.integration.test_tools_skill_manage import _call, _ctx, skill

from hermes.agent import Session, SessionOptions
from hermes.core.fs import FileLock
from hermes.tools.knowledge.skills import SkillSettings, curator_library, manage, view
from hermes.tools.knowledge.skills.manage import replay
from hermes.tools.knowledge.skills.tools import skill_view
from hermes.tools.registry.types import ToolContext

pytestmark = pytest.mark.platforms("posix")


@pytest.mark.parametrize("action", ["delete", "patch", "create"])
def test_review_fork_restricts_skill_writes_and_tracks_its_own_work(tmp_path: Path, action: str) -> None:
    op = {"action": action, "name": "tea"}
    if action != "delete":
        op["content"] = skill("tea", "Boil water.\n")
    steps = [{"text": "Steep for three minutes."},
             {"tool_calls": [{"name": "skill_manage", "arguments": {"operations": [op]}}]},
             {"text": "Done."}]
    with provider(tmp_path, steps, "memory:\n  nudge_interval: 1\nskills:\n  creation_nudge_interval: 1\n") as (
            home, env, log):
        local = home.path / "skills"
        md = local / "tea" / "SKILL.md"
        if action != "create":
            md.parent.mkdir(parents=True)
            md.write_text(skill("tea"))
        with Session.open(home, environ=env, cwd=tmp_path / "work", options=SessionOptions(source="cli")) as session:
            session.run_turn("How do I make tea?")
            end = time.monotonic() + 30
            while any(t.name == "bg-review" for t in threading.enumerate()) and time.monotonic() < end:
                time.sleep(0.02)
        chats = [b for b in bodies(log) if b.get("tools")]
        assert len(chats) == 3
        result = json.loads(chats[2]["messages"][-1]["content"])
        if action == "create":
            assert result["success"] and md.read_text() == op["content"]
            assert json.loads((local / ".usage.json").read_text())["tea"]["created_by"] == "agent"
        else:
            assert not result["success"] and md.read_text() == skill("tea")


def _review(root: Path, config: str = "") -> ToolContext:
    ctx = _ctx(root, config)
    ctx.state.reviewed_skills = set()
    for name in ("tea", "drinks"):
        directory = ctx.home.path / "skills" / name
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(skill(name))
    return ctx


def _view(ctx: ToolContext, file_path: str = "") -> None:
    payload = json.loads(skill_view({"name": "tea", "file_path": file_path}, ctx))
    assert payload["success"]


def test_review_views_the_source_without_running_skill_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = _review(tmp_path)
    calls = []
    monkeypatch.setattr(view, "preprocess", lambda content, *_: calls.append("preprocess") or content)
    monkeypatch.setattr(view, "ensure_deps", lambda *_: calls.append("install"))
    _view(ctx)
    assert not calls


def test_the_exact_revision_must_be_loaded_in_this_review(tmp_path: Path) -> None:
    ctx = _review(tmp_path)
    directory = ctx.home.path / "skills" / "tea"
    md = directory / "SKILL.md"
    patch = {"action": "patch", "name": "tea", "old_string": "Step one.", "new_string": "Infuse."}
    assert _call(ctx, patch)["_read_before_write_required"]
    _view(ctx)
    md.write_text(skill("tea", "Step one.\nUpdated by user.\n"))
    assert _call(ctx, patch)["_read_before_write_required"]
    _view(ctx)
    assert _call(ctx, patch)["success"]
    assert md.read_text() == skill("tea", "Infuse.\nUpdated by user.\n")
    note = directory / "references" / "a.md"
    note.parent.mkdir()
    note.write_text("Original")
    write = {"action": "write_file", "name": "tea", "file_path": "references/a.md", "file_content": "New"}
    assert _call(ctx, write)["_read_before_write_required"]
    _view(ctx, "references/a.md")
    assert _call(ctx, write)["success"] and note.read_text() == "New"
    remove = {"action": "remove_file", "name": "tea", "file_path": "references/a.md"}
    assert _call(ctx, remove)["_read_before_write_required"]
    _view(ctx, "references/a.md")
    assert _call(ctx, remove)["success"] and not note.exists()


@pytest.mark.parametrize("case", ["missing", "learn", "hub", "bundled", "locked", "pinned", "same", "blank",
                                  "broken", "absent", "redirected"])
def test_review_refuses_unverified_archives(tmp_path: Path, case: str) -> None:
    ctx = _review(tmp_path)
    local = ctx.home.path / "skills"
    state = local / ".usage.json"
    row = {"created_by": "learn" if case == "learn" else "agent", "pinned": case == "pinned",
           "locked": case == "locked"}
    if case != "missing":
        state.write_text("{" if case == "broken" else json.dumps({"tea": row}))
    if case == "bundled":
        (local / ".bundled_manifest").write_text("tea:stub\n")
    if case == "hub":
        (local / ".hub").mkdir()
        (local / ".hub" / "lock.json").write_text(json.dumps({"installed": {"tea": {"install_path": "tea"}}}))
    if case == "redirected":
        (local / ".archive").symlink_to(tmp_path, target_is_directory=True)
    umbrella = {"same": "tea", "blank": "  ", "absent": "coffee"}.get(case, "drinks")
    removed = _call(ctx, {"action": "delete", "name": "tea", "absorbed_into": umbrella})
    assert not removed["success"] and (local / "tea" / "SKILL.md").read_text() == skill("tea")
    assert not (tmp_path / "tea").exists()


@pytest.mark.parametrize("gate", [False, True])
def test_review_archive_is_reversible_even_after_approval(tmp_path: Path, gate: bool) -> None:
    ctx = _review(tmp_path, "skills:\n  write_approval: true\n" if gate else "")
    local = ctx.home.path / "skills"
    state = local / ".usage.json"
    state.write_text(json.dumps({"tea": {"created_by": "agent"}}))
    removed = _call(ctx, {"action": "delete", "name": "tea", "absorbed_into": "drinks"})
    if gate:
        assert removed["staged"] and (local / "tea" / "SKILL.md").is_file()
        staged = ctx.home.path / "pending" / "skills" / f"{removed['pending_id']}.json"
        ctx.state.reviewed_skills = None
        removed = json.loads(replay(json.loads(staged.read_text())["payload"], ctx))
    assert removed["success"] and not (local / "tea").exists()
    assert (local / ".archive" / "tea" / "SKILL.md").read_text() == skill("tea")
    assert json.loads(state.read_text())["tea"]["state"] == "archived"
    ledger = json.loads((local / ".curator_ledger.jsonl").read_text())
    assert ledger["evidence"] == {"archived": True, "absorbed_into": "drinks", "session_id": "it"}
    curator_library.change(ctx.home, SkillSettings.parse(ctx.home, ctx.config, ctx.environ), "tea", "restore",
                           ledger=True, prune_builtins=False)
    assert (local / "tea" / "SKILL.md").read_text() == skill("tea")


def test_chain_can_patch_its_own_edits_in_one_batch(tmp_path: Path) -> None:
    ctx = _review(tmp_path)
    _view(ctx)
    patch = {"action": "patch", "name": "tea", "old_string": "Step one.", "new_string": "Infuse."}
    next_patch = {**patch, "old_string": "Infuse.", "new_string": "Steep."}
    assert _call(ctx, patch, next_patch)["success"]
    md = ctx.home.path / "skills" / "tea" / "SKILL.md"
    assert md.read_text() == skill("tea", "Steep.\n")
    assert _call(ctx, {**patch, "old_string": "Steep."})["_read_before_write_required"]


def test_review_honors_job_references_even_in_a_paused_job(tmp_path: Path) -> None:
    ctx = _review(tmp_path)
    local = ctx.home.path / "skills"
    (local / ".usage.json").write_text(json.dumps({"tea": {"created_by": "agent"}}))
    jobs = ctx.home.mkdir("cron") / "jobs.json"
    original = json.dumps({"jobs": [{"id": "brew", "enabled": False, "skills": ["tea"]}]})
    jobs.write_text(original)
    removed = _call(ctx, {"action": "delete", "name": "tea", "absorbed_into": "drinks"})
    assert not removed["success"] and "scheduled job" in removed["error"]
    assert (local / "tea" / "SKILL.md").read_text() == skill("tea") and jobs.read_text() == original


@pytest.mark.parametrize("action", ["patch", "create", "delete"])
def test_changes_while_awaiting_approval_keep_the_user_version(tmp_path: Path, action: str) -> None:
    ctx = _review(tmp_path, "skills:\n  write_approval: true\n")
    local = ctx.home.path / "skills"
    state = local / ".usage.json"
    md = local / "tea" / "SKILL.md"
    _view(ctx)
    if action == "create":
        md.unlink()
        md.parent.rmdir()
    state.write_text(json.dumps({"tea": {"created_by": "agent"}}))
    op = {"action": action, "name": "tea"}
    if action == "delete":
        op["absorbed_into"] = "drinks"
    else:
        op["content"] = skill("tea", "Steep.\n")
    staged = _call(ctx, op)
    assert staged["staged"]
    if action == "create":
        md = local / "another" / "tea" / "SKILL.md"
        md.parent.mkdir(parents=True)
    md.write_text(skill("tea", "User update.\n"))
    if action == "delete":
        state.write_text(json.dumps({"tea": {"created_by": "learn"}}))
    pending = ctx.home.path / "pending" / "skills" / f"{staged['pending_id']}.json"
    ctx.state.reviewed_skills = None
    applied = json.loads(replay(json.loads(pending.read_text())["payload"], ctx))
    assert not applied["success"] and md.read_text() == skill("tea", "User update.\n")
    assert len(list(local.rglob("SKILL.md"))) == 2


def test_review_never_edits_from_a_repeat_view_stub(tmp_path: Path) -> None:
    ctx = _review(tmp_path)
    _view(ctx)
    repeated = json.loads(skill_view({"name": "tea"}, ctx))
    assert not repeated.get("dedup") and repeated["content"] == skill("tea")


def test_target_lock_is_resolved_after_waiting_for_the_name_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _review(tmp_path)
    folder = ctx.home.path / "skills" / "tea"
    target = tmp_path / "target"
    paths: list[Path] = []
    acquire = FileLock.acquire

    def waiting(lock: FileLock) -> None:
        if not paths:
            folder.rename(target)
            folder.symlink_to(target, target_is_directory=True)
        paths.append(Path(lock.path))
        acquire(lock)

    monkeypatch.setattr(FileLock, "acquire", waiting)
    with manage._locked(manage._skills(ctx), ["tea"]):
        pass
    expected = hashlib.sha256(str(target.resolve()).encode()).hexdigest()
    assert paths[-1].name == f"{expected}.lock"
