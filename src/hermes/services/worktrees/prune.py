"""A read-only plan followed by a fresh ownership and content check for every removal."""

import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Literal

from hermes.core.config.views import WorktreesSection
from hermes.core.home import Home
from hermes.services.worktrees import snapshot
from hermes.services.worktrees.archive import archives
from hermes.services.worktrees.audit import (
    Inspection,
    Tree,
    _baseline,
    branches,
    external,
    inspect,
    inspections,
    size_mb,
)
from hermes.services.worktrees.git import Git
from hermes.services.worktrees.ownership import Owners, owners


@dataclass(frozen=True, slots=True)
class Decision:
    name: str
    path: str
    action: str
    reason: str
    age_hours: float
    mtime: float = 0
    force: bool = False
    verdict: str = ""
    size_mb: int | None = None
    tier_hours: float = 0
    planned_at: float = 0

    def as_json(self) -> dict[str, object]:
        """`main`'s decision row, keys in its order. Its `branch` and `lock_state` are never filled here (a lock
        or a live owner is the `action`), so they stay null."""
        return {"name": self.name, "path": self.path, "action": self.action, "reason": self.reason,
                "age_hours": self.age_hours, "branch": None, "mtime": self.mtime, "force": self.force,
                "verdict": self.verdict, "lock_state": None, "size_mb": self.size_mb, "tier_hours": self.tier_hours,
                "planned_at": self.planned_at}


@dataclass(frozen=True, slots=True)
class Plan:
    tree: Inspection
    decision: Decision
    operation: Literal["keep", "remove", "archive"] = "keep"


@dataclass(slots=True)
class Reclaimed:
    repo: str
    dry_run: bool
    actions: list[str] = field(default_factory=list)
    preserved: list[Tree] = field(default_factory=list)
    sweep: list[Decision] = field(default_factory=list)

    def as_json(self) -> dict[str, object]:
        """`hermes worktree prune --json`."""
        return {"repo": self.repo, "dry_run": self.dry_run, "actions": self.actions,
                "preserved": [asdict(tree) for tree in self.preserved],
                "sweep": [decision.as_json() for decision in self.sweep]}


def _activity(git: Git, tree: Inspection) -> float:
    """An edit or deletion deep inside a checkout need not touch the root directory."""
    admin = Path(git.text("rev-parse", "--absolute-git-dir"))
    signals = {admin / "HEAD", admin / "logs" / "HEAD", git.path}
    for change in tree.changes:
        item = git.path / change[3:]
        signals.add(item)
        parent = item.parent
        while parent != git.path and not parent.exists() and git.path in parent.parents:
            parent = parent.parent
        signals.add(parent)
    return max(p.lstat().st_mtime for p in signals if p.exists() or p.is_symlink())


def _plan(repo: Git, tree: Inspection, active: Owners, settings: WorktreesSection, days: float | None) -> Plan:
    entry = tree.checkout
    path = entry.path
    initial = Decision(path.name, str(path), "skip-young", "younger than its age tier", round(tree.age / 3600, 1))
    if pin := active.using(entry):
        return Plan(tree, replace(initial, action=pin[0], reason=pin[1]))
    if tree.blocked:
        if tree.blocked.startswith("kanban"):
            return Plan(tree, replace(initial, action="skip-kanban", reason="owned by kanban gc"))
        action = "skip-live-lock" if entry.locked else "keep-unarchivable"
        return Plan(tree, replace(initial, action=action, reason=tree.blocked))
    now = time.time()
    tier = 24 if path.name.startswith(("session-", "hermes-", "subagent-")) else 72
    git = repo.at(path)
    touched = _activity(git, tree)
    idle = now - touched
    too_recent = days is not None and idle < days * 86400
    clean = tree.published and not tree.changes
    if idle < tier * 3600:
        # An explicit prune may still remove clean merged trees younger than the automatic sweep's tier.
        return Plan(tree, initial, "remove" if clean and not too_recent else "keep")
    verdict = "reap" if clean else "dirty" if tree.changes else "unpushed"
    decision = replace(initial, age_hours=round(idle / 3600, 1), mtime=touched, force=idle >= 72 * 3600,
                       tier_hours=tier, planned_at=now, verdict=verdict)
    if too_recent:
        return Plan(tree, replace(decision, reason=f"idle {decision.age_hours:.1f}h (--older-than {days:g})"))
    if clean:
        return Plan(tree, replace(decision, action="remove", reason="clean and merged/pushed"), "remove")
    cap = settings.archive_max_file_mb * 1024 * 1024
    if cap > 0 and any((path / name).lstat().st_size > cap for name in tree.untracked):
        return Plan(tree, replace(decision, action="keep-large-untracked", reason="untracked file over size cap"))
    reason = "uncommitted changes" if tree.changes else "unpushed commits"
    if settings.archive_dirty:
        return Plan(tree, replace(decision, action="archive-remove", reason=reason), "archive")
    amount = size_mb(path) if settings.max_total_gb > 0 else None
    return Plan(tree, replace(decision, action=f"keep-{verdict}", reason=reason, size_mb=amount))


def _budget(plans: list[Plan], limit_gb: int) -> None:
    if limit_gb <= 0:
        return
    total = sum(plan.decision.size_mb or 0 for plan in plans)
    for i, plan in sorted(enumerate(plans), key=lambda pair: pair[1].decision.mtime):
        if total <= limit_gb * 1024:
            return
        if amount := plan.decision.size_mb:
            reason = f"{plan.decision.reason}; over worktrees.max_total_gb={limit_gb:g}"
            plans[i] = Plan(plan.tree, replace(plan.decision, action="archive-remove", reason=reason), "archive")
            total -= amount


def _remove(repo: Git, home: Home, plan: Plan, settings: WorktreesSection, days: float | None) -> str:
    checkout = plan.tree.checkout
    path = checkout.path
    git = repo.at(path)
    ref = ""
    try:
        if plan.operation == "archive":
            state = snapshot.contents(git)
            ref = snapshot.save(repo, checkout, state, plan.decision.reason)
            if snapshot.contents(git).fingerprint != state.fingerprint:
                raise ValueError("checkout changed during archive")
        linked = repo.checkouts()
        if checkout not in linked:
            raise ValueError("checkout moved or was locked")
        baseline = _baseline(repo, repo.refs("refs/heads/"), linked[0])
        current = inspect(repo, checkout, baseline, time.time())
        if current.blocked or current.changes != plan.tree.changes or current.published != plan.tree.published:
            raise ValueError("checkout changed during prune")
        actual = _plan(repo, current, owners(home, repo.env, {path}), settings, days)
        if actual.operation != plan.operation and not (
            plan.operation == "archive" and actual.decision.action in ("keep-dirty", "keep-unpushed")
        ):
            raise ValueError(actual.decision.reason)
        if ref:
            if snapshot.contents(git).fingerprint != state.fingerprint:
                raise ValueError("checkout changed during archive")
            repo.run("worktree", "remove", "--force", str(path))
            return f"archived + removed → {ref}"
        repo.run("worktree", "remove", str(path))
        return f"removed {path.name}"
    except (OSError, ValueError) as error:
        return f"archived, kept ({error}) → {ref}" if ref else f"kept {path.name} ({error})"


def _trees(repo: Git, home: Home, settings: WorktreesSection, days: float | None, result: Reclaimed,
           keep: Path | None) -> None:
    linked = repo.checkouts()
    found = [tree for tree in inspections(repo, linked) if tree.checkout.path != keep]
    active = owners(home, repo.env, {item.checkout.path for item in found})
    plans = [_plan(repo, tree, active, settings, days) for tree in found]
    _budget(plans, settings.max_total_gb)
    for plan in plans:
        result.sweep.append(plan.decision)
        report = plan.tree.report(days, measure=False)
        if plan.operation == "keep":
            if plan.decision.action not in ("skip-live-lock", "skip-live-process", "skip-kanban"):
                result.preserved.append(report if report.verdict == "keep" else replace(
                    report, verdict="keep", reason=plan.decision.reason, untracked=[]))
        elif not result.dry_run:
            result.actions.append(_remove(repo, home, plan, settings, days))
        elif plan.decision.action == "skip-young":
            result.actions.append(f"would remove {report.name} ({report.reason})")
    stale = [e.path for e in external(repo, linked) if e.missing and not e.locked]
    if stale:
        if not result.dry_run:
            repo.run("worktree", "prune")
        verb = "would prune" if result.dry_run else "pruned"
        result.actions.extend(f"{verb} stale registration {name}" for name in stale)
    if not result.dry_run and settings.archive_retention_days > 0 and (settings.archive_dirty or settings.max_total_gb):
        cutoff = time.time() - settings.archive_retention_days * 86400
        for arc in archives(repo):
            if 0 < arc.created < cutoff and arc.meta.get("version") == 1 and arc.meta.get("index_commit"):
                repo.run("update-ref", "--no-deref", "-d", arc.ref, arc.sha)
                result.actions.append(f"deleted expired archive {arc.ref}")


def _branches(repo: Git, home: Home, initial: dict[str, str], result: Reclaimed) -> None:
    tips, records = branches(repo, repo.checkouts())
    protected = owners(home, repo.env, set()).branches
    for branch in records:
        if branch.verdict != "delete" or branch.name in protected or initial.get(branch.name) != tips[branch.name]:
            continue
        if result.dry_run:
            result.actions.append(f"would delete branch {branch.name} ({branch.reason})")
        elif all(c.branch != branch.name for c in repo.checkouts()):
            # The expected old tip makes this fail if another process moved the branch during the audit.
            repo.run("update-ref", "--no-deref", "-d", f"refs/heads/{branch.name}", tips[branch.name])
            result.actions.append(f"deleted branch {branch.name}")


def prune(repo: Git, home: Home, settings: WorktreesSection, days: float | None, *,
          dry_run: bool, trees_only: bool, branches_only: bool, keep: Path | None = None) -> Reclaimed:
    """`hermes worktree prune`'s reclaim; *keep* is a tree left out whatever it holds (`/worktree prune` never
    reaps the tree its conversation works in, as `main`'s doesn't)."""
    if settings.problems:
        raise ValueError("Invalid worktrees configuration. Check your profile before pruning.")
    result = Reclaimed(str(repo.path), dry_run)
    initial = repo.refs("refs/heads/") if not trees_only else {}
    if not branches_only:
        _trees(repo, home, settings, days, result, keep)
    if not trees_only:
        _branches(repo, home, initial, result)
    return result
