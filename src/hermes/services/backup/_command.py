"""The two commands and every line they print (the wording is `main`'s)."""

from __future__ import annotations

import os
import secrets
import shutil
import zipfile
from collections.abc import Mapping
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from hermes.core import fs, paths, proc
from hermes.core.home import Home, ProfileStore
from hermes.services.backup import _archive, _restore, _rules, _snapshot, _sqlite

if TYPE_CHECKING:
    from hermes.services.backup import _keephost


class Invocation(Protocol):
    """What a handler reads from the CLI's context."""

    @property
    def home(self) -> Home: ...
    @property
    def environ(self) -> Mapping[str, str]: ...
    @property
    def args(self) -> Any: ...


def _user_home(environ: Mapping[str, str]) -> Path:
    return Path(paths.user_home(environ) or os.path.expanduser("~"))


def shown(path: Path, environ: Mapping[str, str]) -> str:
    try:
        return "~/" + path.relative_to(_user_home(environ)).as_posix()
    except ValueError:
        return str(path)


def size_text(n: float) -> str:
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024.0
        if n < 1024:
            return f"{n:.1f} {unit}"
    return f"{n / 1024.0:.1f} TB"


def _capped(header: str, lines: list[str], indent: str) -> None:
    print(header)
    for line in lines[:10]:
        print(f"{indent}{line}")
    if len(lines) > 10:
        print(f"{indent}... and {len(lines) - 10} more")


# --- hermes backup -----------------------------------------------------------------------------


def backup_command(ctx: Invocation) -> int:
    if getattr(ctx.args, "quick", False):
        return _quick(ctx)
    root = ctx.home.root
    if not root.is_dir():
        print(f"Error: Hermes home directory not found at {root}")
        return 1
    lock = fs.FileLock(root / ".backup.lock", timeout=0.25)
    try:
        lock.acquire()
    except fs.LockTimeout:
        print("Error: another Hermes backup is already running")
        return 2
    try:
        return _full(ctx, root)
    finally:
        lock.release()


def _output(raw: str | None, environ: Mapping[str, str]) -> Path:
    name = _archive.default_name(datetime.now())
    out = Path(paths.expand_user(raw, environ)).resolve() if raw else _user_home(environ) / name
    if raw and out.is_dir():
        out = out / name
    if out.suffix.lower() != ".zip":
        out = out.with_suffix(out.suffix + ".zip")
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def _full(ctx: Invocation, root: Path) -> int:
    args = ctx.args
    try:
        out = _output(getattr(args, "output", None), ctx.environ)
    except OSError as error:
        print(f"Error: cannot write backup to {getattr(args, 'output', None)}: {error}")
        return 1
    print(f"Scanning {shown(root, ctx.environ)} ...")
    entries, excluded = _archive.walk(root, out)
    if not entries:
        print("No files to back up.")
        return 0
    count = len(entries)
    print(f"Backing up {count} files ...")
    paused = bool(getattr(args, "routines_paused", False))
    report = _archive.write(
        root, out, entries, routines_paused=paused, on_progress=lambda i: print(f"  {i}/{count} files ...")
    )
    print(
        f"\nBackup {'incomplete' if report.errors else 'complete'}: {out}\n"
        f"  Files:       {count}\n"
        f"  Original:    {size_text(report.original)}\n"
        f"  Compressed:  {size_text(out.stat().st_size)}\n"
        f"  Time:        {report.seconds:.1f}s"
    )
    if excluded:
        print("\n  Excluded directories:\n" + "\n".join(f"    {d}/" for d in sorted(excluded)))
    if report.errors:
        _capped(f"\n  Archive kept, but {len(report.errors)} file(s) could not be added:", report.errors, "  ")
    else:
        print(f"\nRestore with: hermes import {out.name}")
    keep = int(getattr(args, "keep", 0) or 0)
    if (
        keep
        and not report.errors
        and out.name.startswith(_archive.PREFIX)
        and (pruned := _archive.prune(out.parent, keep))
    ):
        print(f"  Pruned {pruned} older {_archive.PREFIX}*.zip (keeping {keep}).")
    if paused:
        print(f"\nRoutines paused: {report.paused}")
    return 1 if report.errors else 0


def _quick(ctx: Invocation) -> int:
    home = ctx.home.path
    lock = fs.FileLock(home / ".backup.lock", timeout=0.25)
    try:
        lock.acquire()
    except fs.LockTimeout:
        print("Error: another Hermes backup is already running")
        return 2
    try:
        snap = _snapshot.take(home, getattr(ctx.args, "label", None))
    finally:
        lock.release()
    if snap is None:
        print("No state files found to snapshot.")
        return 0
    for rel in snap.failed:
        print(f"  ⚠ Snapshot: SQLite safe copy FAILED for {rel} — file may be locked or corrupted")
    if snap.failed:
        print("  ⚠ CRITICAL: could not snapshot DB file(s): " + ", ".join(snap.failed))
    print(f"State snapshot created: {snap.id}")
    print(
        f"  {min(len(_snapshot.listed(home)), _snapshot.KEEP)} snapshot(s) stored in "
        f"{shown(home, ctx.environ)}/state-snapshots/"
    )
    print(f"  Restore with: /backup snapshot restore {snap.id}")
    return 0


# --- hermes import -----------------------------------------------------------------------------


def import_command(ctx: Invocation) -> int:
    args = ctx.args
    zip_path = Path(paths.expand_user(args.zipfile, ctx.environ)).resolve()
    if not zip_path.is_file():
        print(f"Error: File not found: {zip_path}")
        return 1
    if not zipfile.is_zipfile(zip_path):
        print(f"Error: Not a valid zip file: {zip_path}")
        return 1
    home = ctx.home.path
    with zipfile.ZipFile(zip_path) as zf:
        names = _restore.files(zf)
        if (reason := _restore.not_a_backup(names)) is not None:
            print(f"Error: {reason}")
            return 1
        prefix = _restore.prefix_of(names)
        print(f"Backup contains {len(names)} files")
        print(f"Target: {shown(home, ctx.environ)}")
        if prefix:
            print(f"Detected archive prefix: {prefix!r} (will be stripped)")
        if ((home / "config.yaml").exists() or (home / ".env").exists()) and not args.force:
            answer = _confirm()
            if answer is None:
                return 1
            if not answer:
                return 0
        return _import(ctx, zf, names, prefix, home, zip_path)


def _confirm() -> bool | None:
    print()
    print("Warning: Target directory already has Hermes configuration.")
    print("Importing will overwrite existing files with backup contents.")
    print()
    try:
        answer = input("Continue? [y/N] ").strip().lower()
    except EOFError, KeyboardInterrupt:
        print("\nAborted.")
        return None
    if answer not in ("y", "yes"):
        print("Aborted.")
        return False
    return True


def _live_profiles(home: Path) -> set[str]:
    store = ProfileStore(home)
    try:
        return {p.name for p in store.profiles()}
    except OSError:
        return set()


def _import(ctx: Invocation, zf: zipfile.ZipFile, names: list[str], prefix: str, home: Path, zip_path: Path) -> int:
    args = ctx.args
    live = _live_profiles(home)
    members = _restore.plan(names, prefix, live.__contains__)
    print("\nChecking archive integrity ...")
    created = not home.exists()
    home.mkdir(parents=True, exist_ok=True)
    stage = home / f"{_rules.STAGE_PREFIX}{secrets.token_hex(8)}"
    try:
        need = _restore.needed_bytes(zf, members)
        free = shutil.disk_usage(home).free
        if need > free:
            print(
                f"Error: the backup needs {size_text(need)} of free space next to {shown(home, ctx.environ)}, "
                f"and {size_text(free)} is free; nothing was restored."
            )
            return 1
        stage.mkdir(mode=0o700)
        try:
            staged = _restore.stage(zf, members, stage)
        except _restore.Damaged as damaged:
            _capped(
                f"Error: backup archive is damaged ({len(damaged.bad)} member(s) fail to decompress or fail "
                "their CRC); nothing was restored:",
                damaged.bad,
                "  ",
            )
            return 1
        except OSError as error:
            print(f"Error: could not unpack the backup ({error}); nothing was restored.")
            return 1
        print(f"\nImporting {len(names)} files ...")
        if not getattr(args, "keep_host", False) and (
            getattr(args, "messaging_off", False) or getattr(args, "routines_paused", False)
        ):
            flag = "--messaging-off" if getattr(args, "messaging_off", False) else "--routines-paused"
            print(f"\nImport refused; no files restored: {flag} needs --keep-host")
            return 1
        with ExitStack() as held:
            if (owner := _hold_homes(home, members, held)) is not None:
                print(
                    f"\nImport refused; no files restored: Exclusive maintenance refused: Gateway runtime already "
                    f"owns profile {owner}. Drain and stop the gateway, then retry."
                )
                return 1
            policy = None
            if getattr(args, "keep_host", False):
                policy = _keep_host(home, members, staged, args, zip_path)
                if policy is None:
                    return 1
            return _publish_all(ctx, zf, members, staged, home, policy)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        if created and home.is_dir() and not any(home.iterdir()):
            home.rmdir()


def _hold_homes(home: Path, members: list[_restore.Member], held: ExitStack) -> Path | None:
    """Hold the gateway lock of every profile home the import writes into where a gateway has run, for
    the whole import, so none runs on files being replaced; the home a running gateway holds, or None."""
    homes = {home} | {
        home / "profiles" / m.parts[1]
        for m in members
        if len(m.parts) >= 3 and m.parts[0] == "profiles" and not m.parts[1].startswith(".") and not m.external
    }
    for path in sorted(homes):
        lock = path / "gateway.lock"
        if (path / "gateway.lock.lease").exists():  # this build's gateway: a kernel lease
            lease = proc.acquire(lock, timeout=5)
            if isinstance(lease, proc.Held):
                return path
            held.callback(lease.release)
        elif lock.exists():  # `main`'s gateway: an exclusive flock on the file itself
            fd = os.open(lock, os.O_RDONLY)
            held.callback(os.close, fd)
            if not fs.try_lock(fd):
                return path
    return None


def _keep_host(
    home: Path, members: list[_restore.Member], staged: dict[str, Path], args: Any, source: Path
) -> _keephost.KeepHost | None:
    from hermes.services.backup import _keephost

    try:
        policy = _keephost.KeepHost(
            home,
            members,
            messaging_off=bool(getattr(args, "messaging_off", False)),
            routines_paused=bool(getattr(args, "routines_paused", False)),
            had=_keephost.had_profiles(members, staged),
        )
        if (folder := policy.linked_folder()) is not None:
            raise _keephost.Refused(
                f"{folder} is a linked folder; nothing was restored. Replace the link with a "
                "real folder, or import without --keep-host"
            )
        print("\nKeeping what this host set up (--keep-host):")
        print("\n".join(policy.summary()))
        policy.begin(source)
    except _keephost.Refused as refused:
        print(f"\nImport refused; no files restored: {refused}")
        return None
    return policy


def _publish_all(
    ctx: Invocation,
    zf: zipfile.ZipFile,
    members: list[_restore.Member],
    staged: dict[str, Path],
    home: Path,
    policy: _keephost.KeepHost | None,
) -> int:
    started = datetime.now()
    outcome = _restore.Outcome()
    user_home = _user_home(ctx.environ)
    new_mode = _restore.umask_mode()
    total, names = len(members), {m.name for m in members}
    for member in members:
        if member.fate is _restore.Fate.SKIP or (
            policy is not None and not member.external and policy.skips(member.parts)
        ):
            outcome.preserved.append(member.shown)
            continue
        if member.fate is _restore.Fate.SILENT:
            continue
        if member.fate is _restore.Fate.BLOCKED:
            outcome.errors.append(f"  {member.shown}: path traversal blocked")
            continue
        base = user_home if member.external else home
        try:
            if policy is None or member.external:
                _restore.publish(member, staged[member.name], base, zf, outcome, new_mode)
            else:
                with policy.lock(member):
                    policy.transform(member, staged[member.name], policy.archive_env(names, zf.read, member))
                    _restore.publish(member, staged[member.name], base, zf, outcome, new_mode)
        except (OSError, ValueError) as error:
            outcome.errors.append(f"  {member.shown}: {error}")
            continue
        outcome.restored += 1
        outcome.external += member.external
        if outcome.restored % 500 == 0:
            print(f"  {outcome.restored}/{total} files ...")
    if policy is not None:
        outcome.errors.extend(policy.finish(outcome.errors))
    _summary(ctx, outcome, home, (datetime.now() - started).total_seconds())
    return 1 if outcome.errors else 0


def _summary(ctx: Invocation, outcome: _restore.Outcome, home: Path, seconds: float) -> None:
    where = shown(home, ctx.environ)
    print()
    print(
        f"Import {'incomplete' if outcome.errors else 'complete'}: {outcome.restored} files restored in {seconds:.1f}s"
    )
    print(f"  Target: {where}")
    if outcome.external:
        print(f"\n  Restored {outcome.external} memory-provider file(s) to their original location(s) outside {where}.")
    if outcome.errors:
        _capped(f"\n  Warnings ({len(outcome.errors)} files skipped):", outcome.errors, "")
    for index, (_parent, _child, units, title) in enumerate(_sqlite.COUNTED):
        rows = [(rel, before, after) for rel, kind, before, after in outcome.shrunk if kind == index]
        if not rows:
            continue
        print(f"\n  ⚠ {title} replaced by older backup contents:")
        for rel, before, after in rows:
            print(f"    {rel}: {before[0]} {units[0]} / {before[1]} {units[1]} -> {after[0]} / {after[1]}")
        print(
            "    Anything recorded after the backup was taken is not in it. To restore a newer snapshot, start "
            "`hermes` in a terminal and run `/backup snapshot list`, then `/backup snapshot restore <id>` "
            "(CLI only)."
        )
    if outcome.preserved:
        _capped(
            f"\n  Preserved {len(outcome.preserved)} runtime state file(s) (kept this machine's, not the backup's):",
            sorted(outcome.preserved),
            "    ",
        )
    _profiles_and_gateway(home)
    if outcome.errors:
        print(
            f"Import incomplete: {len(outcome.errors)} file(s) were not restored (see Warnings above). "
            "Fix the cause and re-run the import."
        )
    else:
        print("Done. Your Hermes configuration has been restored.")


def _profiles_and_gateway(home: Path) -> None:
    profiles = home / "profiles"
    restored = (
        sorted(
            p.name for p in profiles.iterdir() if p.is_dir() and ((p / "config.yaml").exists() or (p / ".env").exists())
        )
        if profiles.is_dir()
        else []
    )
    print()
    if not (home / "hermes-agent").is_dir():
        print("Note: The hermes-agent codebase was not included in the backup.")
        print("  If this is a fresh install, run: hermes update")
    if restored:
        print("\nTo re-enable gateway services for profiles:")
        for name in restored:
            print(f"  hermes -p {name} gateway install")
    print("\nStart the gateway to activate cron jobs and messaging:\n  hermes gateway run")
