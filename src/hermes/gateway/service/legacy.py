"""Gateway units an older install left under the pre-rename name (`hermes.service`), which fight the current
`hermes-gateway` unit for the bot token (a SIGTERM flap loop, main PR #5646): finding them and removing them
(`hermes gateway migrate-legacy`, main's `remove_legacy_hermes_units`).

Only names on an explicit list whose `ExecStart` runs a Hermes gateway count, so a profile's unit or a
third-party `hermes.service` is never touched.
"""

import contextlib
import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.gateway.service.login import SYSTEM_UNITS
from hermes.gateway.service.systemd import systemctl, user_units

NAMES = ("hermes.service",)
# What a legacy unit's ExecStart contains when it runs a Hermes gateway.
_MARKERS = ("hermes_cli.main gateway", "hermes_cli/main.py gateway", "gateway/run.py", " hermes gateway ",
            "/hermes gateway ")


@dataclass(frozen=True, slots=True)
class LegacyUnit:
    name: str
    path: Path
    system: bool

    @property
    def scope(self) -> str:
        return "system" if self.system else "user"


def find(environ: Mapping[str, str]) -> list[LegacyUnit]:
    found = []
    for system, folder in ((False, user_units(environ)), (True, SYSTEM_UNITS)):
        for name in NAMES:
            path = folder / name
            try:
                if not path.exists():
                    continue
                text = path.read_text(encoding="utf-8-sig", errors="ignore")
            except OSError:
                continue
            if any(marker in text for marker in _MARKERS):
                found.append(LegacyUnit(name, path, system))
    return found


def _confirm(question: str) -> bool:
    """`main`'s yes/no prompt, default yes: an empty answer, or no input at all, is yes; anything but
    y/yes/n/no asks again."""
    while True:
        try:
            answer = input(f"{question} [Y/n]: ").strip().lower()
        except EOFError:
            print()
            return True
        if (chosen := {"": True, "y": True, "yes": True, "n": False, "no": False}.get(answer)) is not None:
            return chosen


def _remove(units: list[LegacyUnit], environ: Mapping[str, str], *, system: bool) -> tuple[int, list[Path]]:
    removed, remaining = 0, []
    for unit in units:
        stopped = False
        try:
            for action, timeout in (("stop", 90), ("disable", 30)):
                done = systemctl(environ, action, unit.name, system=system, timeout=timeout)
                if done.returncode:
                    raise RuntimeError(f"systemctl {action} {unit.name} exited with status {done.returncode}")
                stopped = True
            unit.path.unlink(missing_ok=True)
            print(f"  ✓ Removed {unit.path}")
            removed += 1
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            print(f"  ⚠ Could not remove {unit.path}: {error}")
            remaining.append(unit.path)
            if stopped:   # it failed after the stop: say how to bring the gateway back
                print(f"    It was stopped; if no other gateway runs, start it again with: "
                      f"systemctl {'' if system else '--user '}start {unit.name}")
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        systemctl(environ, "daemon-reload", system=system, timeout=30)
    return removed, remaining


def remove(environ: Mapping[str, str], *, ask: bool, dry_run: bool) -> tuple[int, list[Path]]:
    """Stop, disable and delete each legacy unit (after asking unless not *ask*); (removed, still there).
    System-scope units need root: without it they stay, and the person is told how to remove them."""
    units = find(environ)
    if not units:
        print("No legacy Hermes gateway units found.")
        return 0, []
    print("\nLegacy Hermes gateway unit(s) found:")
    for unit in units:
        print(f"  {unit.path}  ({unit.scope} scope)")
    print()
    if dry_run:
        print("(dry-run — nothing removed)")
        return 0, [unit.path for unit in units]
    if ask and not _confirm("Remove these legacy units?"):
        print("Skipped. Run again with: hermes gateway migrate-legacy")
        return 0, [unit.path for unit in units]
    removed, remaining = 0, []
    if user := [unit for unit in units if not unit.system]:
        removed, remaining = _remove(user, environ, system=False)
    if system := [unit for unit in units if unit.system]:
        if os.geteuid() != 0:
            print()
            print("⚠ System-scope legacy units require root to remove.")
            print("    Re-run with: sudo hermes gateway migrate-legacy")
            remaining += [unit.path for unit in system]
        else:
            more, left = _remove(system, environ, system=True)
            removed, remaining = removed + more, remaining + left
    print()
    if remaining:
        print(f"⚠ {len(remaining)} legacy unit(s) still present — see messages above.")
    else:
        print(f"✓ Removed {removed} legacy unit(s).")
    return removed, remaining
