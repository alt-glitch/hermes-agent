"""What `hermes update` saves before it moves any code (`updates.pre_update_backup`, `--backup`, `--no-backup`).

- `quick` (the default): a state snapshot of the invoking profile's home and of every sibling profile's, each under
  its own `state-snapshots/` (the code swap and the gateway restart touch every profile: `main` #66140), files over
  1 GiB skipped so a bloated `state.db` never stalls an update.
- `full`: the same snapshots, then a zip of the whole root under `<root>/backups/pre-update-<stamp>.zip`
  (restorable with `hermes import`), the newest `updates.backup_keep` (5) kept.
- `off`: nothing (`--no-backup` says so; the config's off is silent, as the person chose it).
A backup that fails never stops the update; it says so before any code moves (`main` #114592).
"""

import enum
import sqlite3
import time
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from hermes.core.json import JsonValue
from hermes.core.units import ByteCount, byte_count
from hermes.services.backup import take_snapshot, write_archive

PREFIX: Final = "pre-update-"
SNAPSHOT_KEEP: Final = 1
MAX_FILE: Final = 1 << 30
DEFAULT_KEEP: Final = 5


class Mode(enum.Enum):
    OFF = "off"
    QUICK = "quick"
    FULL = "full"


_ALIASES: Final = {
    "off": Mode.OFF,
    "false": Mode.OFF,
    "none": Mode.OFF,
    "disabled": Mode.OFF,
    "no": Mode.OFF,
    "quick": Mode.QUICK,
    "snapshot": Mode.QUICK,
    "full": Mode.FULL,
    "zip": Mode.FULL,
    "true": Mode.FULL,
    "yes": Mode.FULL,
}


def mode_of(updates: Mapping[str, JsonValue], *, backup: bool, no_backup: bool) -> Mode:
    """`--no-backup` beats `--backup`, which beats `updates.pre_update_backup` (legacy booleans: true is full,
    false is off); an unknown value is `quick`."""
    if no_backup:
        return Mode.OFF
    if backup:
        return Mode.FULL
    raw = updates.get("pre_update_backup", "quick")
    if raw is True:
        return Mode.FULL
    if raw is False:
        return Mode.OFF
    return _ALIASES.get(str(raw).strip().lower(), Mode.QUICK)


@dataclass(frozen=True, slots=True)
class Saved:
    """What was saved: the invoking profile's snapshot id, each sibling's, and the zip (full mode)."""

    snapshot: str | None
    siblings: Mapping[str, str]
    archive: Path | None


def siblings(root: Path, invoking: Path) -> list[tuple[str, Path]]:
    """(name, home) of every other profile of the install: the root (`default`) and each `profiles/<name>`."""
    found: list[tuple[str, Path]] = []
    mine = invoking.resolve()
    if root.is_dir() and root.resolve() != mine:
        found.append(("default", root))
    try:
        entries = sorted((root / "profiles").iterdir())
    except OSError:
        entries = []
    found += [(e.name, e) for e in entries if e.is_dir() and e.name != "default" and e.resolve() != mine]
    return found


def save(root: Path, home: Path, mode: Mode, keep: int, say: Callable[[str], None]) -> Saved:
    """Take what `mode` asks for; never raises (a failure is said and the update goes on)."""
    if mode is Mode.OFF:
        return Saved(None, {}, None)
    taken = _snapshot(home)
    if taken:
        say(f"◆ Pre-update snapshot: {taken}")
    others: dict[str, str] = {}
    for name, sibling in siblings(root, home):
        if found := _snapshot(sibling):
            others[name] = found
    if others:
        say("◆ Sibling profile snapshot(s): " + ", ".join(f"{k}={v}" for k, v in sorted(others.items())))
    if not taken:
        say("  ⚠ Pre-update snapshot FAILED — no recovery point was saved.")
        say("  Continuing with update (set updates.pre_update_backup: off to silence this).")
        say("")
    elif mode is Mode.QUICK:
        say("")
    archive = _full(root, max(keep, 1), say) if mode is Mode.FULL else None
    return Saved(taken, others, archive)


def _snapshot(home: Path) -> str | None:

    try:
        taken = take_snapshot(home, "pre-update", keep=SNAPSHOT_KEEP, max_file_size=MAX_FILE, prune_label_only=True)
    except (OSError, sqlite3.Error, ValueError):  # one profile's snapshot never stops the others or the update
        return None
    return taken.id if taken is not None else None


def _full(root: Path, keep: int, say: Callable[[str], None]) -> Path | None:
    """`<root>/backups/pre-update-<stamp>.zip`, older complete ones beyond `keep` removed."""

    say("◆ Creating pre-update backup...")
    folder = root / "backups"
    started = time.monotonic()
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        out = folder / f"{PREFIX}{datetime.now():%Y-%m-%d-%H%M%S}.zip"
        report = write_archive(root, out)
    except (OSError, sqlite3.Error, ValueError, zipfile.BadZipFile) as error:  # the update goes on without it
        say(f"  ⚠ Backup failed: {error}")
        say("  Continuing with update.")
        say("")
        return None
    if not report.complete or not out.exists():
        say("  ⚠ Backup skipped (no files found or write failed); continuing update.")
        say("")
        return None
    _prune(folder, keep)
    size = byte_count(out.stat().st_size)
    say(f"  Saved:    {out} ({_bytes(size)}, {time.monotonic() - started:.1f}s)")
    say(f"  Restore:  hermes import {out}")
    say("  Disable:  set updates.pre_update_backup: quick (or off) in config.yaml")
    say("")
    return out


def _prune(folder: Path, keep: int) -> None:
    complete = sorted(
        p for p in folder.glob(f"{PREFIX}*.zip") if p.is_file() and not p.name.endswith(".incomplete.zip")
    )
    for old in complete[:-keep]:
        old.unlink(missing_ok=True)


def _bytes(size: ByteCount) -> str:
    """`main`'s `format_bytes`: whole bytes, then one decimal of KB, MB, GB, TB."""
    value = float(size)
    if value < 1024:
        return f"{int(value)} B"
    for unit in ("KB", "MB", "GB"):
        value /= 1024.0
        if value < 1024:
            return f"{value:.1f} {unit}"
    return f"{value / 1024.0:.1f} TB"


__all__ = ["DEFAULT_KEEP", "Mode", "Saved", "mode_of", "save", "siblings"]
