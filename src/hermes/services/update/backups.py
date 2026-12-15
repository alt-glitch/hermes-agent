"""What `hermes update` saves before it moves any code (`updates.pre_update_backup`, `--backup`, `--no-backup`).

- `quick` (the default): a state snapshot of the invoking profile's home and of every sibling profile's, each under
  its own `state-snapshots/` (the code swap and the gateway restart touch every profile: `main` #66140), files over
  1 GiB skipped so a bloated `state.db` never stalls an update.
- `full`: the same snapshots, then a zip of the whole root under `<root>/backups/pre-update-<stamp>.zip`
  (restorable with `hermes import`), the newest `updates.backup_keep` (5) kept.
- `off`: nothing (`--no-backup` says so; the config's off is silent, as the person chose it).
A backup that fails never stops the update; it says so before any code moves (`main` #114592). The screen is
`main`'s (`update_cmd_maint._run_pre_update_backup`), line for line.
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
from hermes.core.units import byte_count
from hermes.services.backup import take_snapshot, write_archive
from hermes.services.backup.commands import shown, size_text
from hermes.services.update.state_guard import after_snapshot

PREFIX: Final = "pre-update-"
SNAPSHOT_KEEP: Final = 1
MAX_FILE: Final = 1 << 30
DEFAULT_KEEP: Final = 5


class Mode(enum.Enum):
    OFF = "off"
    QUICK = "quick"
    FULL = "full"


# `main`'s `_BACKUP_MODE_ALIASES`. An unquoted yes/no/on/off is already a boolean when the config is read.
_ALIASES: Final = {
    "off": Mode.OFF,
    "false": Mode.OFF,
    "none": Mode.OFF,
    "disabled": Mode.OFF,
    "full": Mode.FULL,
    "zip": Mode.FULL,
    "true": Mode.FULL,
    "quick": Mode.QUICK,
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


@dataclass(slots=True)
class PreUpdate:
    """One update's backup: taken before any code moves (`take`), kept for the checks after it (`saved`)."""

    root: Path
    home: Path
    mode: Mode
    keep: int
    environ: Mapping[str, str]
    saved: Saved | None = None

    def take(self, say: Callable[[str], None]) -> str | None:
        self.saved = save(self.root, self.home, self.mode, self.keep, say, self.environ)
        return self.saved.snapshot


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


def save(
    root: Path, home: Path, mode: Mode, keep: int, say: Callable[[str], None], environ: Mapping[str, str]
) -> Saved:
    """Take what `mode` asks for; never raises (a failure is said and the update goes on). `environ` names the
    account home the saved zip is shown under (`~/...`)."""
    if mode is Mode.OFF:
        return Saved(None, {}, None)
    try:
        taken, detail = _snapshot(home), ""
    except (OSError, sqlite3.Error, ValueError) as error:  # said below, and the update goes on
        taken, detail = None, f" ({error})"
    if taken:
        after_snapshot(home, taken, say, max_bytes=byte_count(MAX_FILE))
        say(f"◆ Pre-update snapshot: {taken}")
    others: dict[str, str] = {}
    for name, sibling in siblings(root, home):
        try:
            found = _snapshot(sibling)
        except (OSError, sqlite3.Error, ValueError):  # one profile's snapshot never stops the others or the update
            found = None
        if found:
            others[name] = found
    if others:
        say("◆ Sibling profile snapshot(s): " + ", ".join(sorted(others)))
    if not taken:
        say(f"  ⚠ Pre-update snapshot FAILED — no recovery point was saved{detail}.")
        say("  Continuing with update (set updates.pre_update_backup: off to silence this).")
        say("")
    elif mode is Mode.QUICK:
        say("")
    archive = _full(root, home, max(keep, 1), say, environ) if mode is Mode.FULL else None
    return Saved(taken, others, archive)


def _snapshot(home: Path) -> str | None:
    taken = take_snapshot(home, "pre-update", keep=SNAPSHOT_KEEP, max_file_size=MAX_FILE, prune_label_only=True)
    return taken.id if taken is not None else None


def _full(root: Path, home: Path, keep: int, say: Callable[[str], None], environ: Mapping[str, str]) -> Path | None:
    """`<root>/backups/pre-update-<stamp>.zip`, older complete ones beyond `keep` removed. Shown as `main` shows
    it: under the invoking home's `~/` form, or whole when the invoking home is a profile's."""

    say("◆ Creating pre-update backup...")
    folder = root / "backups"
    started = time.monotonic()
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        out = folder / f"{PREFIX}{datetime.now():%Y-%m-%d-%H%M%S}.zip"
        complete = write_archive(root, out).complete and out.exists()
    except (OSError, sqlite3.Error, ValueError, zipfile.BadZipFile):  # main's helper returns None for these too
        complete = False
    if not complete:
        say("  ⚠ Backup skipped (no files found or write failed); continuing update.")
        say("")
        return None
    _prune(folder, keep)
    try:
        where = f"{shown(home, environ)}/{out.relative_to(home).as_posix()}"
    except ValueError:
        where = str(out)
    say(f"  Saved:    {where} ({size_text(out.stat().st_size)}, {time.monotonic() - started:.1f}s)")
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


__all__ = ["DEFAULT_KEEP", "Mode", "PreUpdate", "Saved", "mode_of", "save", "siblings"]
