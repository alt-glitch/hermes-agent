"""Command-line controls for the profile's skills curator."""

import json
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from typing import Any

from hermes.agent.checkpoints.maintenance import format_bytes
from hermes.cli.context import Context
from hermes.core.config.store import Config, ConfigStore, Unreadable
from hermes.core.config.views import CuratorSection, SkillsSection
from hermes.core.profiles.ownership import ProfileOwner
from hermes.services import maintenance
from hermes.tools.knowledge.skills import (
    SkillSettings,
    curator,
    curator_backup,
    curator_ledger,
    curator_purge,
    curator_restore,
)
from hermes.tools.knowledge.skills import curator_library as library


def _confirm(prompt: str, cancel: str = "cancelled", eof_prefix: str = "\n") -> bool:
    """Ask *prompt*; anything but y/yes prints *cancel* (after *eof_prefix* when the input ended)."""
    try:
        if input(prompt).strip().lower() in ("y", "yes"):
            return True
    except (EOFError, KeyboardInterrupt):
        print(eof_prefix, end="")
    print(cancel)
    return False


# `curator.<key>` counts below 1 fall back to their default, as the curator itself reads them.
_COUNT_DEFAULTS = {"interval_hours": 168, "stale_after_days": 14, "archive_after_days": 30}


def _count(options: CuratorSection, key: str) -> int:
    value = getattr(options, key)
    return value if value >= 1 else _COUNT_DEFAULTS[key]


def _usage(ctx: Context, skills: library.Library) -> None:
    args = ctx.args
    rows = skills.usage()
    if args.provenance:
        rows = [row for row in rows if row["provenance"] == args.provenance]
    if args.sort == "recent":
        rows.sort(key=lambda row: row["last_activity_at"] or "", reverse=True)
    elif args.sort == "activity":
        rows.sort(key=lambda row: row["activity_count"], reverse=True)
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    if not rows:
        print("curator: no skills found")
        return
    kinds = [row["provenance"] for row in rows]
    print(f"skills: {len(rows)} total  (agent={kinds.count('agent')}  bundled={kinds.count('bundled')}  "
          f"hub={kinds.count('hub')}  external={kinds.count('external')}  plugin={kinds.count('plugin')})\n")
    print(f"  {'skill':40s}  {'origin':8s}  {'use':>4s}  {'view':>4s}  {'patch':>5s}  {'act':>4s}  last_activity")
    for row in rows:
        print(f"  {row['name'][:40]:40s}  {row['provenance']:8s}  {row['use_count']:>4d}  {row['view_count']:>4d}  "
              f"{row['patch_count']:>5d}  {row['activity_count']:>4d}  {_when(row['last_activity_at'])}")


def _rows(title: str, rows: list[dict[str, Any]]) -> None:
    print(f"\n{title}:")
    for row in rows:
        print(f"  {row['name']:40s}  activity={row['activity_count']:3d}  use={row['use_count']:3d}  "
              f"view={row['view_count']:3d}  patches={row['patch_count']:3d}  "
              f"last_activity={_when(row['last_activity_at'])}")


def _status(ctx: Context, options: CuratorSection, skills: library.Library) -> None:
    data = curator.state(ctx.home)
    print(f"curator: {'PAUSED' if data.get('paused') else 'ENABLED' if options.enabled else 'DISABLED'}")
    print(f"  runs:           {data.get('run_count', 0)}")
    print(f"  last run:       {_when(data.get('last_run_at'))}")
    first, *rest = str(data.get("last_run_summary") or "(none)").splitlines() or [""]
    print(f"  last summary:   {first}")
    for line in rest:
        print(f"                  {line}")
    if report := data.get("last_report_path"):
        print(f"  last report:    {report}{'' if Path(report).exists() else ' (missing)'}")
    hours = _count(options, "interval_hours")
    print(f"  interval:       every {f'{hours // 24}d' if hours % 24 == 0 and hours >= 24 else f'{hours}h'}")
    print(f"  stale after:    {_count(options, 'stale_after_days')}d unused")
    print(f"  archive after:  {_count(options, 'archive_after_days')}d unused")
    print(f"  consolidate:    {'on' if options.consolidate else 'off (prune-only; LLM merge pass opt-in)'}")
    if locked := sorted(name for name, record in skills.records.items() if record.get("locked")):
        print(f"\nlocked ({len(locked)}): {', '.join(locked)}  "
              "(the agent cannot change these; `hermes curator unlock <skill>` lifts it)")
    rows = skills.curated()
    if not rows:
        print("\nno curator-managed skills")
        _unmanaged_summary(skills)
        return
    kinds = [row["provenance"] for row in rows]
    print(f"\ncurator-managed skills: {len(rows)} total  "
          f"(agent-created={kinds.count('agent')}  bundled={kinds.count('bundled')})")
    for state in ("active", "stale", "archived"):
        print(f"  {state:10s} {sum(1 for row in rows if row.get('state', 'active') == state)}")
    if pinned := [row["name"] for row in rows if row.get("pinned")]:
        print(f"\npinned ({len(pinned)}): {', '.join(pinned)}")
    _unmanaged_summary(skills)
    active = [row for row in rows if row.get("state", "active") == "active"]
    if not active:
        return
    _rows("least recently active (top 5)",
          sorted(active, key=lambda row: row["last_activity_at"] or row.get("created_at") or "")[:5])

    def busy(row: dict[str, Any]) -> tuple[int, str]:
        return row["activity_count"], row["last_activity_at"] or ""

    most = sorted(active, key=busy, reverse=True)[:5]
    if most[0]["activity_count"] > 0:
        _rows("most active (top 5)", most)
    _rows("least active (top 5)", sorted(active, key=busy)[:5])


def _unmanaged_summary(skills: library.Library) -> None:
    rows = skills.unmanaged()
    if not rows:
        return
    legacy = sum(1 for row in rows if not row["has_provenance_key"])
    print(f"\nunmanaged (no provenance marker): {len(rows)} total")
    print(f"  pre-dates marker    {legacy}")
    print(f"  foreground-created  {len(rows) - legacy}")
    print("  never auto-staled or archived — `hermes curator adopt <name>` hands one over")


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
    if not ctx.args.yes and not _confirm("Proceed? [y/N] "):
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
        if not ctx.args.yes and not _confirm("Restore this mutation's before-state? [y/N] "):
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
    if not ctx.args.yes and not _confirm(f"Permanently delete {len(candidates)} archived skill(s)? [y/N] "):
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
        archive = settings.local / ".archive"
        names = sorted(path.name for path in archive.iterdir() if path.is_dir()) if archive.is_dir() else []
        print("\n".join(names) if names else "curator: no archived skills")
        return 0
    skills = library.Library.read(settings, prune_builtins=options.prune_builtins)
    ledger = config.view(SkillsSection).ledger

    def change(name: str, operation: str) -> Path | None:
        return library.change(ctx.home, settings, name, operation, ledger=ledger,
                              prune_builtins=options.prune_builtins)

    match action:
        case "status":
            _status(ctx, options, skills)
        case "usage":
            _usage(ctx, skills)
        case "pin" | "unpin":
            return _pin(skills, args.skill, action == "pin", change)
        case "lock" | "unlock":
            return _lock(skills, args.skill, action == "lock", change)
        case "list-unmanaged":
            _list_unmanaged(skills)
        case "adopt":
            return _adopt(ctx, skills, change)
        case "archive":
            return _archive(skills, args.skill, change)
        case "restore":
            return _restore_skill(skills, settings.local, args.skill, change)
        case "prune":
            return _prune(ctx, options, skills, change)
        case _:
            raise ValueError("Unknown curator operation")
    return 0


type _Change = Callable[[str, str], Path | None]

# Pin and unpin, in `main`'s words: refused (not agent-made), refused (could not be recorded), recorded on a
# skill the curator does not manage, done.
_PIN_WORDS = {
    True: ("cannot pin (only agent-created skills participate in curation)",
           "could not pin '{skill}' — the skill is not curation-eligible (protected built-in or external), or "
           "skills/.usage.json is damaged or not writable. `hermes curator list-unmanaged` shows which skills the "
           "curator tracks.",
           "pinned '{skill}' (recorded; this skill is unmanaged — auto-transitions never consider it. Run "
           "`hermes curator adopt {skill}` to put it under curator management)",
           "pinned '{skill}' (will bypass auto-transitions)"),
    False: ("there's nothing to unpin (curator only tracks agent-created skills)",
            "could not unpin '{skill}' — the skill is not curation-eligible (protected built-in or external), or "
            "skills/.usage.json is damaged or not writable.",
            "unpinned '{skill}' (recorded; this skill is unmanaged — it was never under auto-transitions to begin "
            "with)",
            "unpinned '{skill}'"),
}


def _pin(skills: library.Library, name: str, pinned: bool, change: _Change) -> int:
    not_agent, not_eligible, unmanaged, done = (text.replace("{skill}", name) for text in _PIN_WORDS[pinned])
    if not skills.agent_created(name):
        print(f"curator: '{name}' is bundled or hub-installed — {not_agent}")
        return 1
    if not skills.eligible(name):
        print(f"curator: {not_eligible}")
        return 1
    try:
        change(name, "pin" if pinned else "unpin")
    except (OSError, ValueError):
        print(f"curator: {not_eligible}")
        return 1
    print(f"curator: {done if skills.managed(name) else unmanaged}")
    return 0


def _lock(skills: library.Library, name: str, locked: bool, change: _Change) -> int:
    """Any skill of the profile can be locked; the lock is kept under its folder name, the name printed."""
    verb = "lock" if locked else "unlock"
    if (entry := skills.local.get(name)) is None:
        print(f"curator: no skill named '{name}' in the active profile — nothing to {verb}. "
              "`hermes skills list` shows the names.")
        return 1
    name = entry.skill_dir.name
    try:
        change(entry.name, verb)
    except (OSError, ValueError):
        print(f"curator: could not record the {verb} for '{name}': skills/.usage.json is damaged or not writable. "
              "Repair it or move it aside.")
        return 1
    if locked:
        print(f"curator: locked '{name}'. The agent can no longer change it: skill_manage, write_file, patch and "
              "terminal refuse, in normal turns and the background passes alike, and the curator won't archive "
              "it. It stays readable and auto-loadable, and you can still edit it yourself. Unlock with "
              f"`hermes curator unlock {name}`.")
    else:
        print(f"curator: unlocked '{name}'. The agent may edit it again.")
    return 0


def _list_unmanaged(skills: library.Library) -> None:
    rows = skills.unmanaged()
    if not rows:
        print("curator: no unmanaged skills — every eligible skill is managed")
        return
    print(f"unmanaged skills ({len(rows)}):")
    for row in rows:
        why = f"created_by:{row.get('created_by') or 'null'}" if row["has_provenance_key"] else "no marker"
        print(f"  {row['name']:44s} activity={row['activity_count']:4d}  "
              f"last_activity={_when(row['last_activity_at']):14s}  ({why})")
    print("\nadopt one with `hermes curator adopt <name>`, or all with `hermes curator adopt --all-unmanaged`")


def _adopt_one(skills: library.Library, name: str, change: _Change) -> tuple[bool, str]:
    if name in skills.hub:
        return False, f"'{name}' is hub-installed; its upstream owns it"
    if name in skills.bundled:
        return False, f"'{name}' is a bundled built-in — it is governed by curator.prune_builtins, not by adoption"
    if name not in skills.local:
        if skills.provenance.get(name) == "external":
            return False, f"'{name}' lives in skills.external_dirs and is read-only to the curator"
        return False, f"skill '{name}' not found"
    if skills.managed(name):
        return True, f"'{name}' is already curator-managed"
    try:
        change(name, "adopt")
    except (OSError, ValueError):
        return False, f"could not mark '{name}' as curator-managed"
    return True, f"adopted '{name}' into curator management"


def _adopt(ctx: Context, skills: library.Library, change: _Change) -> int:
    args = ctx.args
    names = list(args.skill)
    if args.all_unmanaged:
        if names:
            print("curator: pass either skill names or --all-unmanaged, not both")
            return 1
        names = [row["name"] for row in skills.unmanaged()]
        if not names:
            print("curator: no unmanaged skills to adopt")
            return 0
    if not names:
        print("curator: name a skill to adopt, or pass --all-unmanaged")
        return 1
    if args.dry_run:
        print(f"curator: would adopt {len(names)} skill(s) (dry run):")
        for name in names:
            print(f"  + {name}")
        return 0
    if args.all_unmanaged and not args.yes:
        print(f"curator: adopt {len(names)} unmanaged skill(s) into curator management?")
        print("  they become eligible for automatic staleness + archival")
        if not _confirm("  proceed? [y/N] ", "curator: aborted", eof_prefix=""):
            return 1
    failed = 0
    for name in names:
        ok, message = _adopt_one(skills, name, change)
        print(f"curator: {message}")
        failed += not ok
    if len(names) > 1:
        print(f"curator: adopted {len(names) - failed}/{len(names)}")
    return 1 if failed else 0


def _archive_one(skills: library.Library, name: str, change: _Change) -> tuple[bool, str]:
    """Archive *name* by the person's hand: what `main`'s archive refuses, in its words, else where it went."""
    if name not in skills.local and skills.provenance.get(name) == "external":
        return False, (f"skill '{name}' lives in skills.external_dirs; external skills are read-only to the "
                       "curator")
    if not skills.eligible(name):
        if name in skills.hub:
            return False, f"skill '{name}' is hub-installed; never archive"
        return False, f"skill '{name}' is a bundled built-in; enable curator.prune_builtins to allow pruning it"
    if name not in skills.local:
        return False, f"skill '{name}' not found"
    try:
        target = change(name, "archive")
    except (OSError, ValueError) as error:
        return False, str(error)
    return True, f"archived to {target}"


def _archive(skills: library.Library, name: str, change: _Change) -> int:
    if skills.records.get(name, {}).get("pinned"):
        print(f"curator: '{name}' is pinned — unpin first with `hermes curator unpin {name}`")
        return 1
    ok, message = _archive_one(skills, name, change)
    print(f"curator: {message}")
    return 0 if ok else 1


def _restore_skill(skills: library.Library, local: Path, name: str, change: _Change) -> int:
    if name in skills.hub:
        message = f"skill '{name}' is now hub-installed; restore would shadow the upstream version"
    elif name in skills.bundled and not skills.prune_builtins:
        message = f"skill '{name}' is now bundled; restore would shadow the upstream version"
    elif not (local / ".archive").exists():
        message = "no archive directory"
    elif not any(key == name for key, _path in library.archive_paths(local)):
        message = f"skill '{name}' not found in archive"
    elif (local / name).exists():
        message = f"destination already exists: {local / name}"
    else:
        try:
            print(f"curator: restored to {change(name, 'restore')}")
            return 0
        except (OSError, ValueError) as error:
            message = str(error)
    print(f"curator: {message}")
    return 1


def _prune(ctx: Context, options: CuratorSection, skills: library.Library, change: _Change) -> int:
    args = ctx.args
    days = _count(options, "archive_after_days") if args.days is None else args.days
    if days < 1:
        print(f"curator: --days must be >= 1 (got {days})", file=sys.stderr)
        return 2
    now = datetime.now(UTC)
    found = []
    for row in skills.curated():
        last = library.date(row["last_activity_at"] or row.get("created_at"))
        if row.get("pinned") or row.get("state") == "archived" or last is None:
            continue
        if (idle := max(0, (now - last).days)) >= days:
            found.append((row["name"], idle))
    if not found:
        print(f"curator: nothing to prune (no unpinned skills idle >= {days}d)")
        return 0
    found.sort(key=lambda pair: -pair[1])
    print(f"curator: {len(found)} skill(s) idle >= {days}d:")
    for name, idle in found:
        print(f"  {name:40s} idle {idle}d")
    if args.dry_run:
        print("\n(dry run — no changes made)")
        return 0
    if not args.yes and not _confirm(f"\nArchive {len(found)} skill(s)? [y/N] ", "curator: aborted"):
        return 1
    failures = [(name, message) for name, _idle in found
                for ok, message in [_archive_one(skills, name, change)] if not ok]
    print(f"\ncurator: archived {len(found) - len(failures)}/{len(found)}")
    if failures:
        print("failures:")
        for name, message in failures:
            print(f"  {name}: {message}")
        return 1
    return 0


def main(ctx: Context) -> int:
    try:
        return _command(ctx)
    except (OSError, ValueError, Unreadable) as error:
        print(f"curator: {error}", file=sys.stderr)
        return 1
