"""Worktree reports share the same records on the terminal and in JSON."""

import json
import math
import time
from collections import Counter
from dataclasses import asdict
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.cli.table.worktree import List
from hermes.core.config.views import WorktreesSection
from hermes.services import worktrees

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.worktree import Prune, Restore


def _size(amount: int | None) -> str:
    if amount is None:
        return "?"
    return f"{amount / 1024:.1f}G" if amount >= 1024 else f"{amount}M"


def _table(report: worktrees.Inventory) -> None:
    if saved := report.archives:
        print(f"{len(saved)} archived worktree(s) (restore with `hermes worktree restore <name>`):")
        for archive in saved:
            age = (time.time() - archive.created) / 86400 if archive.created else 0
            count = sum(1 for _ in archive.skipped)
            extra = f", {count} large untracked file(s) not captured" if count else ""
            print(f"  {archive.name:40} {age:5.1f}d  {archive.branch or 'detached'}  "
                  f"({archive.meta.get('reason') or '?'}{extra})")
        print()
    if not report.trees and not report.external_trees:
        print("No worktrees under .worktrees/ — nothing to reclaim.")
        return
    if trees := report.trees:
        total = sum(t.size_mb or 0 for t in trees)
        reclaim = sum(t.size_mb or 0 for t in trees if t.verdict != "keep")
        print(f"{'TREE':32} {'AGE':>6} {'SIZE':>6} {'VERDICT':13} REASON")
        for tree in sorted(trees, key=lambda t: -(t.size_mb or 0)):
            print(f"{tree.name[:32]:32} {tree.age_days:>5.1f}d {_size(tree.size_mb):>6} "
                  f"{tree.verdict:13} {tree.reason}")
        print(f"\n{len(trees)} tree(s), {_size(total)} total — "
              f"{_size(reclaim)} reclaimable now via `hermes worktree prune`.")
    if external := report.external_trees:
        print(f"\n{len(external)} externally-registered worktree(s) (never touched by prune):")
        for item in external:
            state = "MISSING" if item.missing else "locked" if item.locked else "ok"
            print(f"  {item.path}  [{item.branch or '?'}]  {state}")
        if any(item.missing and not item.locked for item in external):
            print("  Stale registrations (MISSING) are cleaned by `hermes worktree prune` (metadata only).")
    if deletable := sum(b.verdict == "delete" for b in report.branches):
        print(f"{deletable} local branch(es) fully merged/patch-equivalent upstream would also be deleted.")


def overview(ctx: Context) -> int:
    return _show(ctx, List.defaults())


def listing(ctx: Context[List]) -> int:
    return _show(ctx, ctx.args)


def _check_age(days: float | None) -> None:
    if days is not None and (days < 0 or not math.isfinite(days)):
        raise ValueError("--older-than must be a non-negative number of days.")


def _show(ctx: Context[object], args: List) -> int:
    try:
        repo = worktrees.Git.repository(ctx.environ, args.repo)
        _check_age(args.older_than)
        report = worktrees.audit(repo, args.older_than)
    except (OSError, ValueError) as error:
        print(error)
        return 1
    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        _table(report)
    return 0


def restore(ctx: Context[Restore]) -> int:
    try:
        repo = worktrees.Git.repository(ctx.environ, ctx.args.repo)
        result = worktrees.restore(repo, ctx.args.name, ctx.args.path)
    except (OSError, ValueError) as error:
        print(f"✗ {error}")
        return 1
    archive = result.archive
    print(f"✓ Restored {archive.ref} → {result.path}")
    if result.detached:
        print(f"  Detached at {result.head[:12]} (branch {archive.branch or '-'} moved or is checked out "
              "elsewhere); create a branch with `git switch -c <name>`.")
    else:
        print(f"  Branch: {archive.branch}")
    for path, size in archive.skipped:
        print(f"  Not captured (over the size cap): {path} ({size // (1024 * 1024)} MB)")
    return 0


def prune(ctx: Context[Prune]) -> int:
    args = ctx.args
    try:
        repo = worktrees.Git.repository(ctx.environ, args.repo)
        _check_age(args.older_than)
        settings = effective.config(ctx, "hermes worktree prune").view(WorktreesSection)
        result = worktrees.prune(repo, ctx.home, settings, args.older_than, dry_run=args.dry_run,
                                 trees_only=args.trees_only, branches_only=args.branches_only)
    except (OSError, ValueError) as error:
        print(error)
        return 1
    if args.json:
        print(json.dumps(result.as_json(), indent=2))
        return 0
    if not args.branches_only:
        print(f"{'TREE':40} {'IDLE':>7}  {'DECISION':20} REASON")
        for step in sorted(result.sweep, key=lambda s: (s.action, s.name)):
            print(f"{step.name[:40]:40} {step.age_hours:>6.1f}h  {step.action:20} {step.reason}")
        counts = Counter(s.action for s in result.sweep)
        print("Sweep totals: " + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "nothing to do"))
        print()
        if result.preserved:
            print(f"Preserved {len(result.preserved)} tree(s) with real work:")
            for tree in result.preserved:
                print(f"  {tree.name}: {tree.reason}")
    if result.actions:
        print("Attended reclaim (`hermes worktree prune` only; the automatic sweep is the table above):")
        for line in result.actions:
            print(f"  {line}")
        print(f"{len(result.actions)} action(s) {'planned' if args.dry_run else 'done'}.")
    else:
        print("Nothing to reclaim — all trees/branches carry real work or are in use.")
    return 0
