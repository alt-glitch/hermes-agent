"""Forward scheduled skill links during a standalone consolidation, under the jobs lock."""

import stat
from contextlib import ExitStack
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from hermes.core import fs, ids
from hermes.core.home import Home
from hermes.core.json import JsonObject
from hermes.tools.knowledge.skills import SkillEntry, SkillSettings, edits, load_catalog
from hermes.tools.knowledge.skills.hub_sources import contained
from hermes.tools.registry.types import SkillMerge, ToolContext
from hermes.tools.scheduling import jobs
from hermes.tools.scheduling.tool import executions


def checked_store(home: Home) -> jobs.Store:
    for filename in (".jobs.lock", "jobs.json", "output"):
        path = contained(home.path, f"cron/{filename}")
        if filename != "output":
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Cannot safely read the scheduled jobs.")
    return jobs.Store(home, lambda: datetime.now(UTC))


def store(ctx: ToolContext) -> jobs.Store:
    ctx.check_profile()
    return checked_store(ctx.home)


def names(record: JsonObject) -> list[str]:
    """Match cron.record: a legacy singular field may itself be a list."""
    values = record.get("skills")
    if not isinstance(values, (str, list)):
        values = record.get("skill")
    return jobs.skills(None, values)


def _relative(ref: str, entry: SkillEntry) -> str:
    # cron.skills.lookup_name accepts absolute paths, and skill_view accepts
    # category:name. Protect all three local aliases, including paused jobs.
    path = Path(ref).expanduser()
    if path.is_absolute():
        if not path.is_relative_to(entry.root.path):
            return entry.rel if path.resolve() == entry.skill_dir.resolve() else ref
        ref = path.relative_to(entry.root.path).as_posix()
    return ref


def _matches(ref: str, entry: SkillEntry) -> bool:
    return _relative(ref, entry).replace(":", "/", 1) in (entry.name, entry.rel, entry.skill_dir.name)


def referenced(current: jobs.Jobs, entry: SkillEntry) -> bool:
    return any(_matches(ref, entry) for record in current.records() for ref in names(record))


def _plan(current: jobs.Jobs, skills: edits.Skills, name: str, umbrella: str) -> SkillMerge:
    """Keep private job details in the local audit only. A proposal stores only hashes."""
    records = current.records()
    result = SkillMerge(name, umbrella, len(records))
    source = load_catalog(skills.settings).lookup(name)
    if not isinstance(source, SkillEntry):
        raise ValueError("The source skill is no longer available.")
    for record in records:
        before = names(record)
        linked = [ref for ref in before if _matches(ref, source)]
        if not linked:
            continue
        job = ids.job_id(record.get("id"))
        if sum(row.get("id") == job for row in records) != 1:
            raise ValueError("Ambiguous scheduled job id.")
        result.revisions.append(jobs.revision(record))
        mapped = dict.fromkeys(linked, umbrella)
        after = list(dict.fromkeys(mapped.get(ref, ref) for ref in before))
        result.rewrites.append({"job_id": job, "job_name": record.get("name") or job, "before": before,
                                "after": after, "mapped": mapped, "dropped": []})
    return result


def proposal(ctx: ToolContext, skills: edits.Skills, name: str, umbrella: str) -> list[str]:
    with store(ctx).editing() as current:
        return _plan(current, skills, name, umbrella).revisions


def forward(ctx: ToolContext, skills: edits.Skills, current: jobs.Jobs, name: str, umbrella: str,
            rollback: ExitStack) -> SkillMerge:
    plan = _plan(current, skills, name, umbrella)
    approved = ctx.state.approved_job_revisions
    if approved is not None and tuple(plan.revisions) != approved:
        raise ValueError("The scheduled jobs changed since this proposal. Review the merge again.")
    if not plan.rewrites:
        return plan
    if ctx.state.curator != "live":
        raise ValueError("This skill is used by a scheduled job. Update that job before archiving.")
    target = load_catalog(skills.settings).lookup(umbrella)
    if (not isinstance(target, SkillEntry) or target.name != umbrella
            or target.is_disabled(skills.settings.disabled_for("cron"))):
        raise ValueError("The destination is not available for scheduled jobs.")
    cron = store(ctx)
    before = cron.path.read_bytes()
    if cron.read() != current:
        raise ValueError("The scheduled jobs changed.")
    source = load_catalog(skills.settings).lookup(name)
    if not isinstance(source, SkillEntry):
        raise ValueError("The source skill is no longer available.")
    for rewrite in plan.rewrites:
        key = ids.job_id(rewrite["job_id"])
        record = current.find(key)
        if record is None or record.get("fire_claim") or executions.live_execution(cron.cron_dir, key):
            raise ValueError("Wait for the scheduled job to finish before consolidating.")
        # Job-specific trusted project roots can shadow either reviewed skill.
        workdir = record.get("workdir")
        cwd = Path(workdir) if isinstance(workdir, str) and workdir else ctx.home.path
        settings = SkillSettings.parse(ctx.home, ctx.config, ctx.environ, cwd=cwd)
        catalog = load_catalog(settings)
        resolved = catalog.lookup(umbrella)
        if not isinstance(resolved, SkillEntry) or resolved.path != target.path:
            raise ValueError("A scheduled job resolves a different destination skill.")
        for ref in rewrite["mapped"]:
            link = _relative(ref, source)
            match = catalog.lookup(link) or catalog.lookup(link.replace(":", "/", 1))
            if not isinstance(match, SkillEntry) or match.path != source.path:
                raise ValueError("A scheduled job resolves a different source skill.")
        record["skills"] = [*rewrite["after"]]
        record["skill"] = rewrite["after"][0]
    published = cron.encode(current)

    def check(expected: bytes) -> None:
        if store(ctx).path.read_bytes() != expected:
            raise ValueError("The scheduled jobs changed.")

    def undo() -> None:
        if store(ctx).path.read_bytes() == published:
            fs.atomic_write(cron.path, before, mode=0o600, follow_symlinks=False,
                            before_replace=partial(check, published))

    # Publish first, while both skills exist. A crash between the two moves
    # can then leave an extra skill, never a job pointing at an absent one.
    rollback.callback(undo)
    fs.atomic_write(cron.path, published, mode=0o600, follow_symlinks=False, before_replace=partial(check, before))
    check(published)
    return plan
