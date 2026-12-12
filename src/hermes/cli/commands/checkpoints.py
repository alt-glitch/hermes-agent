"""Inspect rollback history and confirm destructive maintenance on this profile's store."""

import time
from collections.abc import Iterable
from typing import TYPE_CHECKING

from hermes.agent.checkpoints import CheckpointStore, maintenance
from hermes.agent.checkpoints.maintenance import format_bytes
from hermes.cli.table.checkpoints import Status

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.checkpoints import Clear, List, Prune


def _age(touched: float | None) -> str:
    if touched is None:
        return "—"
    age = time.time() - touched
    if age < 0:
        return "now"
    for unit, duration in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if age >= duration:
            return f"{int(age / duration)}{unit} ago"
    return "0s ago"


def _archives(items: Iterable[maintenance.LegacyArchive]) -> None:
    for item in items:
        print(f"  {item.name:<40}  {format_bytes(item.size_bytes):>10}")


def overview(ctx: Context) -> int:
    return _report(CheckpointStore.of(ctx.home, ctx.environ), Status.defaults().limit)


def status(ctx: Context[Status | List]) -> int:
    return _report(CheckpointStore.of(ctx.home, ctx.environ), ctx.args.limit or Status.defaults().limit)


def _report(store: CheckpointStore, limit: int) -> int:
    info = maintenance.status(store)
    print(f"Checkpoint base: {info.base}")
    print(f"Total size:      {format_bytes(info.total_size_bytes)}")
    print(f"  store/         {format_bytes(info.store_size_bytes)}")
    print(f"  legacy-*       {format_bytes(info.legacy_size_bytes)}")
    print(f"Projects:        {info.project_count}")
    if info.projects:
        print(f"\n  {'WORKDIR':<60}  {'COMMITS':>7}  {'LAST TOUCH':>12}  STATE")
        recent = sorted(info.projects, key=lambda p: p.last_touch or 0, reverse=True)
        for project in recent[:limit]:
            name = project.workdir or "(unknown)"
            if len(name) > 60:
                name = "…" + name[-59:]
            state = "live" if project.exists else "orphan"
            print(f"  {name:<60}  {project.commits:>7}  {_age(project.last_touch):>12}  {state}")
    if archives := info.legacy_archives:
        print(f"\nLegacy archives ({len(archives)}):")
        _archives(sorted(archives, key=lambda a: a.mtime, reverse=True))
        print("\nClear with: hermes checkpoints clear-legacy")
    return 0


def _confirmed(prompt: str) -> bool:
    try:
        if input(f"{prompt} [y/N]: ").strip().lower() in ("y", "yes"):
            return True
    except (EOFError, KeyboardInterrupt):
        print()
    print("Aborted.")
    return False


def _preview(info: maintenance.StoreStatus) -> set[str]:
    """Show each candidate and retain its identity. The store rescans under lock after the prompt."""
    candidates = {p.hash: f"{p.workdir or '(unknown)'}  ({p.commits} commit(s))"
                  for p in info.projects if not p.exists}
    candidates.update({r.path: f"{r.workdir or '(unknown)'}  (pre-v2 shadow repo)"
                       for r in info.pre_v2_projects if not r.exists})
    if candidates:
        print(f"This will permanently delete {len(candidates)} orphan checkpoint project(s) "
              "whose workdir is not currently reachable:\n")
        for description in candidates.values():
            print(f"  {description}")
        print("\nA workdir can be unreachable because the project was deleted,")
        print("or because an external volume / network share / VPN is down.")
        print("Pass --keep-orphans to prune stale entries only.")
    return set(candidates)


def prune(ctx: Context[Prune]) -> int:
    args = ctx.args
    store = CheckpointStore.of(ctx.home, ctx.environ)
    allowed = None
    if not (args.keep_orphans or args.force):
        allowed = _preview(maintenance.status(store))
        if allowed and not _confirmed("Delete these orphan projects?"):
            return 1
    print("Pruning checkpoint store…")
    print(f"  retention_days:    {args.retention_days}")
    print(f"  delete_orphans:    {not args.keep_orphans}")
    print(f"  max_total_size_mb: {args.max_size_mb}\n")
    result = maintenance.prune(store, retention_days=args.retention_days, max_total_size_mb=args.max_size_mb,
                               delete_orphans=not args.keep_orphans, orphan_allowlist=allowed)
    print(f"Scanned:         {result.scanned}")
    print(f"Deleted orphan:  {result.deleted_orphan}")
    print(f"Deleted stale:   {result.deleted_stale}")
    print(f"Errors:          {result.errors}")
    print(f"Bytes reclaimed: {format_bytes(result.bytes_freed)}")
    return 0


def clear(ctx: Context[Clear]) -> int:
    store = CheckpointStore.of(ctx.home, ctx.environ)
    if not store.base.exists():
        print("Nothing to clear — checkpoint base does not exist.")
        return 0
    info = maintenance.status(store)
    print(f"This will delete the ENTIRE checkpoint base at {info.base}")
    print(f"  size:        {format_bytes(info.total_size_bytes)}")
    print(f"  projects:    {info.project_count}")
    print(f"  legacy dirs: {len(info.legacy_archives)}")
    print("\nAll /rollback history for every working directory will be lost.")
    if not ctx.args.force and not _confirmed("Proceed?"):
        return 1
    freed = maintenance.clear(store)
    if freed is None:
        print("Could not clear checkpoint base (see logs).")
        return 2
    print(f"Cleared. Reclaimed {format_bytes(freed)}.")
    return 0


def clear_legacy(ctx: Context[Clear]) -> int:
    store = CheckpointStore.of(ctx.home, ctx.environ)
    info = maintenance.status(store)
    if not (archives := info.legacy_archives):
        print("No legacy archives to clear.")
        return 0
    print(f"Found {len(archives)} legacy archive(s), total {format_bytes(info.legacy_size_bytes)}:")
    _archives(archives)
    print("\nLegacy archives hold pre-v2 per-project shadow repos, moved aside")
    print("during the single-store migration. Delete when you're confident")
    print("you don't need the old /rollback history.")
    if not ctx.args.force and not _confirmed("Delete all legacy archives?"):
        return 1
    result = maintenance.clear_legacy(store)
    print(f"Deleted {result.deleted_stale} archive(s), reclaimed {format_bytes(result.bytes_freed)}.")
    if result.errors:
        print(f"Could not delete {result.errors} archive(s) (see logs).")
        return 2
    return 0
