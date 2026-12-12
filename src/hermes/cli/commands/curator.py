"""Command-line controls for the profile's skills curator."""

import json
import subprocess
import sys
from datetime import UTC, datetime
from itertools import islice
from typing import Any

from hermes.agent.checkpoints.maintenance import format_bytes
from hermes.cli.context import Context
from hermes.core.config.store import Config, ConfigStore, Unreadable
from hermes.core.config.views import CuratorSection, SkillsSection
from hermes.core.profiles.ownership import ProfileOwner
from hermes.services import maintenance
from hermes.tools.knowledge.skills import (
    ESSENTIAL_SKILLS,
    SkillSettings,
    curator,
    curator_backup,
    curator_ledger,
    curator_purge,
    curator_restore,
)
from hermes.tools.knowledge.skills import curator_library as library


def _confirm(question: str) -> bool:
    try:
        return input(question + " [y/N] ").strip().lower() in ("yes", "y")
    except (EOFError, KeyboardInterrupt):
        return False


def _usage(ctx: Context, rows: list[dict[str, Any]]) -> None:
    args = ctx.args
    if args.provenance:
        rows = [row for row in rows if row["provenance"] == args.provenance]
    rows.sort(key=lambda row: row["name"])
    if args.sort == "recent":
        rows.sort(key=lambda row: row["last_activity_at"] or "", reverse=True)
    elif args.sort == "activity":
        rows.sort(key=lambda row: row["activity_count"], reverse=True)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    print(f"skills: {len(rows)} total")
    print(f"  {'skill':40s}  {'origin':8s}   use  view  patch   act  last_activity")
    for row in rows:
        print(f"  {row['name'][:40]:40s}  {row['provenance']:8s}  "
              f"{row['use_count']:>4}  {row['view_count']:>4}  {row['patch_count']:>5}  "
              f"{row['activity_count']:>4}  {row['last_activity_at'] or 'never'}")


def _status(ctx: Context, options: CuratorSection, rows: list[dict[str, Any]]) -> None:
    data = curator.state(ctx.home)
    state = "disabled" if not options.enabled else "paused" if data.get("paused") else "active"
    print(f"curator: {state} · every {options.interval_hours}h after {options.min_idle_hours}h idle")
    print(f"  stale after {options.stale_after_days} days · archive after {options.archive_after_days} days")
    print(f"  last run: {data.get('last_run_at') or 'never'}")
    if data.get("last_run_summary"):
        print(f"  {data['last_run_summary']}")
    if data.get("last_report_path"):
        print(f"  last report: {data['last_report_path']}/REPORT.md")
    for key in ("pinned", "locked"):
        names = sorted(row["name"] for row in rows if row.get(key))
        if names:
            print(f"{key} ({len(names)}): {', '.join(names)}")
    for row in rows:
        if row["provenance"] == "agent" or (row["provenance"] == "bundled" and options.prune_builtins):
            status = row["state"] if library.managed(row) or row["provenance"] == "bundled" else "unmanaged"
            print(f"  {row['name']:40s} {status}")


def _run(ctx: Context, options: CuratorSection) -> int:
    args = ctx.args
    if not options.enabled:
        print("curator: disabled via config; enable with `curator.enabled: true`")
        return 1
    owner = ProfileOwner.bind(ctx.home.mkdir())
    env = dict(ctx.environ)
    if ctx.ignores_user_config:
        env["HERMES_IGNORE_USER_CONFIG"] = "1"
    if args.background and not args.synchronous and not args.dry_run:
        extra = ["--consolidate"] if args.consolidate else []
        process = subprocess.Popen(
            [sys.executable, "-I", "-m", "hermes.services.maintenance", *curator.worker_args(owner), *extra],
            env={**env, "HERMES_HOME": str(ctx.home.path)}, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"curator: started review {process.pid}")
    else:
        result = maintenance.review(ctx.home, env, preview=args.dry_run, owner=owner, consolidate=args.consolidate)
        print(("auto (preview): " if args.dry_run else "auto: ") + result)
    return 0


def _snapshots(ctx: Context, options: CuratorSection) -> int:
    args = ctx.args
    owner = ProfileOwner.bind(ctx.home.path)
    if args.curator_command == "backup":
        if not options.backup.enabled:
            print("curator: backups are disabled via config (`curator.backup.enabled: false`); re-enable to snapshot")
            return 1
        try:
            path = curator_backup.snapshot(owner, options.backup, args.reason or "manual")
        except OSError:
            print("curator: snapshot failed — check logs (backup disabled or IO error)")
            return 1
        print(f"curator: snapshot created at ~/.hermes/skills/.curator_backups/{path.name}")
        return 0
    rows = curator_backup.available(owner)
    if not rows:
        if args.list:
            print("No curator snapshots yet.")
            return 0
        print("curator: no snapshots exist yet. Take one with `hermes curator backup` or wait for the next curator "
              "run.")
        return 1
    if not args.list:
        for row in rows:
            if not args.backup_id or row.path.name == args.backup_id:
                return _restore(ctx, options, owner, row)
        print(f"curator: no snapshot matching id {args.backup_id!r}.")
        print("Available:")
    header = f"{'id':<24}  {'reason':<40}  {'skills':>6}  {'size':>8}"
    print(header)
    print("─" * len(header))
    for row in rows:
        print(f"{row.path.name:<24}  {(row.reason or '?')[:40]:<40}  {row.skills:>6}  {format_bytes(row.size):>8}")
    return 0 if args.list else 1


def _restore(ctx: Context, options: CuratorSection, owner: ProfileOwner, row: curator_backup.Snapshot) -> int:
    print(f"Rollback target: {row.path.name}")
    print(f"  reason:      {row.reason}")
    print(f"  created_at:  {row.created_at}")
    print(f"  skill files: {row.skills}")
    print(f"  cron jobs:   {row.cron_info}")
    print("\nThis will replace the current ~/.hermes/skills/ tree (a safety snapshot of the current state is taken "
          "first so this is undoable). Cron jobs that still exist will have their skills/skill fields restored "
          "from the snapshot; all other cron fields are left alone.")
    if not ctx.args.yes and not _confirm("Proceed?"):
        return 1
    try:
        report = curator_restore.restore(ctx.home, owner, options.backup, row)
    except (OSError, ValueError) as error:
        print(f"curator: rollback failed — {error}")
        return 1
    print(f"curator: {report}")
    return 0


def _when(timestamp: object) -> str:
    if not timestamp:
        return "never"
    if (stamp := library.date(timestamp)) is None:
        return str(timestamp)
    seconds = int((datetime.now(UTC) - stamp).total_seconds())
    for unit, divisor, limit in (("s", 1, 60), ("m", 60, 3600), ("h", 3600, 86400)):
        if seconds < limit:
            return f"{seconds // divisor}{unit} ago"
    return f"{seconds // 86400}d ago"


def _ledger(ctx: Context) -> int:
    args = ctx.args
    if args.compact:
        rows, before, after, blobs, freed = curator_ledger.compact(ProfileOwner.bind(ctx.home.path))
        print(f"curator: ledger compacted — {rows} entries, {before / 2**20:.1f} MB → {after / 2**20:.1f} MB; "
              f"{blobs} unreferenced blob(s) removed ({freed / 2**20:.1f} MB)")
        return 0
    limit = args.limit or 20
    items = list(islice(curator_ledger.entries(ctx.home.path, args.skill), None if limit < 0 else limit))
    if not items:
        print("curator: ledger is empty (or skills.ledger is disabled).")
        return 0
    print(f"{'id':<14} {'when':<12} {'actor':<8} {'action':<12} skill")
    for row in items:
        evidence = row.get("evidence")
        note = ""
        if isinstance(evidence, dict):
            if target := evidence.get("absorbed_into"):
                note = f"  → absorbed into '{target}'"
            elif target := evidence.get("rollback_target"):
                note = f"  → rollback of {target}"
        print(f"{row.get('id', '?')!s:<14} {_when(row.get('ts')):<12} {row.get('actor', '?')!s:<8} "
              f"{row.get('action', '?')!s:<12} {row.get('skill', '?')}{note}")
    print("\nRoll back a single mutation with `hermes curator rollback <id>`; whole-tree snapshots remain available "
          "via `hermes curator rollback --list`.")
    return 0


def _undo(ctx: Context, config: Config) -> int:
    key = ctx.args.entry_id
    owner = ProfileOwner.bind(ctx.home.path)
    entry = curator_ledger.find(owner.path, key)
    if entry is None:
        print(f"curator: no ledger entry '{key}'. See `hermes curator ledger` for entry ids, or use "
              "`--id <snapshot>` for whole-tree snapshot rollback.")
        return 1
    print(f"Rollback target: ledger entry {key}")
    for label, field in (("action", "action"), ("skill", "skill"), ("actor", "actor"), ("when", "ts")):
        print(f"  {label + ':':7s} {entry.get(field, '?')}")
    try:
        print(f"  files:  {curator_ledger.touched(entry)}")
        if not ctx.args.yes and not _confirm("Restore this mutation's before-state?"):
            return 1
        if not config.view(SkillsSection).ledger:
            raise ValueError("pre-rollback safety capture failed (ledger disabled).")
        result = curator_ledger.rollback(ctx.home, owner, entry)
    except (ValueError, OSError) as error:
        print(f"curator: rollback failed — {error}")
        return 1
    print(f"curator: {result}")
    return 0


def _purge(ctx: Context, options: CuratorSection, *, ledger: bool) -> int:
    days = options.archive_ttl_days if ctx.args.days is None else ctx.args.days
    if days <= 0:
        print("curator: purge disabled (curator.archive_ttl_days is 0). Set the config key or pass --days N "
              "to purge archives older than N days.")
        return 1
    owner = ProfileOwner.bind(ctx.home.path)
    candidates = curator_purge.eligible(owner, days)
    if not (owner.path / "skills" / ".archive").exists():
        print("curator: no archive directory — nothing to purge.")
        return 0
    if not candidates:
        print(f"curator: no archived skills older than {days}d.")
        return 0
    print(f"Archived skills older than {days}d:")
    for item in candidates:
        print(f"  {item.path.name}")
    if ctx.args.dry_run:
        print("(dry run — nothing deleted)")
        return 0
    if not ledger:
        print("Warning: skills.ledger is disabled. No recovery copy will be saved.")
    if not ctx.args.yes and not _confirm(f"Permanently delete {len(candidates)} archived skill(s)?"):
        return 1

    def check() -> None:
        if ctx.ignores_user_config:
            return
        latest = ConfigStore(owner.path).load(lookup=ctx.environ.get)
        if latest.view(SkillsSection).ledger != ledger or (
                ctx.args.days is None and latest.view(CuratorSection).archive_ttl_days != days):
            raise ValueError("Archive settings changed. Review the list again before purging.")

    curator_purge.purge(ctx.home, owner, days, candidates, ledger=ledger, check=check)
    audit = "Ledger entries recorded." if ledger else "No ledger entries recorded."
    print(f"curator: purged {len(candidates)} archived skill(s). {audit}")
    return 0


def _command(ctx: Context) -> int:
    args = ctx.args
    action = args.curator_command or "status"
    if action in ("pause", "resume"):
        curator.state(ctx.home, paused=action == "pause")
        print("curator: paused" if action == "pause" else "curator: resumed")
        return 0
    store = ConfigStore(ctx.home.path)
    config = Config({}) if ctx.ignores_user_config else store.load(lookup=ctx.environ.get)
    options = config.view(CuratorSection)
    if action == "ledger":
        return _ledger(ctx)
    if action == "purge":
        return _purge(ctx, options, ledger=config.view(SkillsSection).ledger)
    if action == "rollback" and args.entry_id:
        return _undo(ctx, config)
    if action in ("backup", "rollback"):
        return _snapshots(ctx, options)
    if action == "run":
        return _run(ctx, options)
    settings = SkillSettings.parse(ctx.home, config, ctx.environ)
    if action == "list-archived":
        archived = list(library.archive_paths(settings.local))
        print(f"archived skills: {len(archived)}")
        for name, path in archived:
            print(f"  {name}  {path}")
        return 0

    def change(name: str, operation: str) -> None:
        library.change(ctx.home, settings, name, operation, ledger=config.view(SkillsSection).ledger,
                       prune_builtins=options.prune_builtins)
        print(f"curator: {operation} '{name}'")

    if action in ("pin", "unpin", "lock", "unlock", "archive", "restore"):
        change(args.skill, action)
        return 0
    rows = library.rows(settings)
    if action == "usage":
        _usage(ctx, rows)
        return 0
    if action == "status":
        _status(ctx, options, rows)
        return 0
    candidates = [row for row in rows if row["name"] not in ESSENTIAL_SKILLS and row["provenance"] == "agent"]
    if action in ("list-unmanaged", "adopt"):
        unmanaged = {row["name"] for row in candidates if not library.managed(row)}
        if action == "list-unmanaged":
            print(f"unmanaged skills: {len(unmanaged)}")
            for name in sorted(unmanaged):
                print(f"  {name}")
            return 0
        if bool(args.skill) == args.all_unmanaged:
            print("curator: specify skill names or --all-unmanaged", file=sys.stderr)
            return 2
        names = sorted(unmanaged) if args.all_unmanaged else args.skill
        if args.all_unmanaged and names and not args.yes and not args.dry_run and not _confirm(
                f"Give the curator control of {len(names)} unmanaged skills?"):
            return 1
    elif action == "prune":
        days = options.archive_after_days if args.days is None else args.days
        if days < 1:
            print("curator: --days must be at least 1", file=sys.stderr)
            return 2
        now = datetime.now(UTC)
        names = []
        for row in candidates:
            if not library.managed(row) or row.get("pinned") or row.get("locked") or row["state"] == "archived":
                continue
            last = library.activity(row) or library.date(row.get("created_at"))
            if last and (now - last).days >= days:
                names.append(row["name"])
                print(f"  {row['name']} idle {(now - last).days}d")
        if names and not args.yes and not args.dry_run and not _confirm(f"Archive {len(names)} skills?"):
            return 1
        action = "archive"
    else:
        raise ValueError("Unknown curator operation")
    for name in names:
        if args.dry_run:
            print(f"dry run: {action} '{name}'")
        else:
            change(name, action)
    return 0


def main(ctx: Context) -> int:
    try:
        return _command(ctx)
    except (OSError, ValueError, Unreadable) as error:
        print(f"curator: {error}", file=sys.stderr)
        return 1
