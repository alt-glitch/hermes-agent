"""A scheduled job must always resolve a verified skill after a curator consolidation."""

import json
from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider
from tests.integration.test_curator_consolidation import _report, _step
from tests.integration.test_review_skills import _review
from tests.integration.test_tools_skill_manage import _call, skill

from hermes.core import fs
from hermes.services import maintenance
from hermes.tools.knowledge.skills import manage, usage
from hermes.tools.knowledge.skills.tools import skill_view
from hermes.tools.registry.types import ToolContext

DELETE = {"action": "delete", "name": "tea", "absorbed_into": "drinks"}


def _library(local: Path) -> Path:
    for name in ("tea", "drinks"):
        (local / name).mkdir(parents=True, exist_ok=True)
        (local / name / "SKILL.md").write_text(skill(name))
    (local / ".usage.json").write_text(json.dumps({n: {"created_by": "agent"} for n in ("tea", "drinks")}))
    jobs = local.parent / "cron" / "jobs.json"
    jobs.parent.mkdir(exist_ok=True)
    jobs.write_text(json.dumps({"meta": 11, "jobs": [
        {"id": "brew", "name": "private schedule", "skill": "tea", "prompt": "private task"},
        {"id": "later", "enabled": False, "skills": ["fruit", "tea", "drinks", "sugar"]},
        {"id": "other", "skills": ["coffee"]}]}))
    return jobs


def _ready(root: Path, *, approval: bool = False) -> tuple[ToolContext, Path]:
    ctx = _review(root, "skills:\n  write_approval: true\n" if approval else "")
    jobs = _library(ctx.home.path / "skills")
    ctx.state.curator = "live"
    for name in ("tea", "drinks"):
        assert json.loads(skill_view({"name": name}, ctx))["success"]
    return ctx, jobs


def _check(jobs: Path) -> None:
    state = json.loads(jobs.read_bytes())
    assert state["meta"] == 11
    assert state["jobs"] == [
        {"id": "brew", "name": "private schedule", "skill": "drinks", "skills": ["drinks"], "prompt": "private task"},
        {"id": "later", "enabled": False, "skill": "fruit", "skills": ["fruit", "drinks", "sugar"]},
        {"id": "other", "skills": ["coffee"]}]
    skills = jobs.parent.parent / "skills"
    assert not (skills / "tea").exists()
    assert (skills / ".archive/tea/SKILL.md").read_text() == skill("tea")


def test_only_the_actual_merge_moves_links_and_reports_the_private_receipt(tmp_path: Path) -> None:
    steps = [_step("skill_view", name="tea"), _step("skill_view", name="drinks"),
             {"tool_calls": [{"name": "skill_manage", "arguments": {"operations": [DELETE]}}]},
             {"text": "Consolidated coffee into juice."}]
    with provider(tmp_path, steps, "curator:\n  consolidate: true\n") as (home, env, log):
        jobs = _library(home.path / "skills")
        maintenance.review(home, env)
        _check(jobs)
        assert "private schedule" not in str(bodies(log)) and "private task" not in str(bodies(log))
        data = _report(home.path)
        assert data["consolidated"] == [{"name": "tea", "into": "drinks"}]
        assert data["counts"]["cron_jobs_rewritten"] == 2
        receipt = data["cron_rewrites"]
        assert receipt["jobs_updated"] == 2 and receipt["jobs_scanned"] == 3
        assert receipt["rewrites"][0] == {"job_id": "brew", "job_name": "private schedule", "before": ["tea"],
                                          "after": ["drinks"], "mapped": {"tea": "drinks"}, "dropped": []}
        assert "private task" not in str(receipt)
        folder = next((home.path / "logs/curator").iterdir())
        assert json.loads((folder / "cron_rewrites.json").read_text()) == receipt
        assert "private schedule" in (folder / "REPORT.md").read_text()


@pytest.mark.parametrize("stale", [False, True])
def test_approval_binds_the_linked_job_set_and_revisions(tmp_path: Path, stale: bool) -> None:
    ctx, jobs = _ready(tmp_path, approval=True)
    before = jobs.read_bytes()
    result = _call(ctx, DELETE)
    assert result["staged"] and jobs.read_bytes() == before
    draft = json.loads((ctx.home.path / "pending/skills" / f"{result['pending_id']}.json").read_bytes())
    assert "2 scheduled jobs" in draft["summary"] and "drinks" in draft["summary"]
    assert "private task" not in str(draft)
    ctx.state.reviewed_skills = None
    ctx.state.curator = None
    if stale:
        jobs.write_bytes(before.replace(b"private task", b"updated"))
    outcome = json.loads(manage.replay(draft["payload"], ctx))
    if stale:
        assert not outcome["success"] and "changed" in outcome["error"]
        assert jobs.read_bytes() == before.replace(b"private task", b"updated")
        assert (ctx.home.path / "skills/tea").exists()
    else:
        assert outcome["success"]
        _check(jobs)


@pytest.mark.parametrize("failed", ["jobs.json", ".usage.json"])
def test_a_failed_publication_leaves_the_original_links_and_skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                 failed: str) -> None:
    ctx, jobs = _ready(tmp_path)
    before = jobs.read_bytes()
    original = fs.atomic_write
    calls = []

    def fail(path, *args, **kwargs):
        calls.append(path.name)
        if path.name == failed:
            raise OSError("simulated full disk")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(fs, "atomic_write", fail)
    monkeypatch.setattr(usage, "atomic_write", fail)
    result = _call(ctx, DELETE)
    assert failed in calls and not result["success"]
    assert jobs.read_bytes() == before
    assert (ctx.home.path / "skills/tea/SKILL.md").read_text() == skill("tea")


def test_a_proposal_cannot_follow_a_copy_into_another_profile_or_its_replacement(tmp_path: Path) -> None:
    ctx, jobs = _ready(tmp_path, approval=True)
    result = _call(ctx, DELETE)
    path = ctx.home.path / "pending/skills" / f"{result['pending_id']}.json"
    payload = json.loads(path.read_bytes())["payload"]
    (tmp_path / "peer").mkdir()
    other, sibling = _ready(tmp_path / "peer", approval=True)
    assert not json.loads(manage.replay(payload, other))["success"]
    assert jobs.read_bytes() == sibling.read_bytes()
    ctx.home.path.rename(tmp_path / "old")
    replacement, current = _ready(tmp_path, approval=True)
    assert not json.loads(manage.replay(payload, replacement))["success"]
    assert (replacement.home.path / "skills/tea").exists()
    assert jobs.read_bytes() == sibling.read_bytes() == current.read_bytes()


def test_a_destination_changed_while_waiting_for_the_usage_lock_stops_the_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, jobs = _ready(tmp_path)
    before = jobs.read_bytes()
    destination = ctx.home.path / "skills/drinks/SKILL.md"
    update = usage._update

    def replace_target(path, change):
        destination.write_text(skill("drinks", "New instructions."))
        return update(path, change)

    monkeypatch.setattr(usage, "_update", replace_target)
    assert not _call(ctx, DELETE)["success"]
    assert (ctx.home.path / "skills/tea").exists() and jobs.read_bytes() == before


def test_legacy_absolute_job_links_move_with_the_verified_source(tmp_path: Path) -> None:
    ctx, jobs = _ready(tmp_path)
    jobs.write_text(json.dumps({"jobs": [{"id": "brew", "skill": str(ctx.home.path / "skills/tea")}]}))
    assert _call(ctx, DELETE)["success"]
    assert json.loads(jobs.read_bytes())["jobs"] == [{"id": "brew", "skill": "drinks", "skills": ["drinks"]}]


@pytest.mark.parametrize("shadow", ["tea", "drinks"])
def test_a_job_workdir_overriding_either_skill_cannot_change_reviewed_instructions(
    tmp_path: Path, shadow: str,
) -> None:
    root = tmp_path / "checkout"
    folder = root / ".hermes" / "skills" / shadow
    folder.mkdir(parents=True)
    (root / ".git").mkdir()
    (folder / "SKILL.md").write_text(skill(shadow, "Different instructions."))
    ctx = _review(tmp_path, f"skills:\n  trusted_project_dirs: [{root}]\n")
    ctx.state.curator = "live"
    jobs = _library(ctx.home.path / "skills")
    for name in ("tea", "drinks"):
        assert json.loads(skill_view({"name": name}, ctx))["success"]
    before = json.dumps({"jobs": [{"id": "brew", "skill": "tea", "workdir": str(root)}]})
    jobs.write_text(before)
    assert not _call(ctx, DELETE)["success"]
    assert jobs.read_text() == before and (ctx.home.path / "skills/tea").exists()
