"""`pm gc`: one pass over everything pm keeps, by one rule per kind.

- Install state dirs of deleted checkouts: gone when the checkout is provably deleted (it sat
  under the data root, or in a `.worktrees/` dir that still exists), or when it is missing and
  the state went unused for `worktrees.install_state_retention_days` (default 14). Never while
  its install lock is held.
- Generations of every family (each install's venv and test environment, every side
  environment): `Family.collect`. `main`'s generations: once no `main` lease is held on them.
- Store entries: gone when no user references them (`Store.collect`), where a user references
  an entry while its install lock is held or its install state names the entry.
"""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pm.disk.fs import Corrupt, Missing, empty_trash, lock_is_held, read_state, remove_tree
from pm.environments.generation import Family
from pm.layout import Layout
from pm.environments.migrate import collect_legacy, convert_store
from pm.environments.state import InstallState
from pm.disk.store import EntryRecord, Store

_DAY = 86400.0


@dataclass(slots=True)
class GcReport:
    store_removed: list[str] = field(default_factory=list)
    store_kept: int = 0
    generations: int = 0
    runtimes: int = 0
    install_states: int = 0
    leased: list[str] = field(default_factory=list)


def retention_days(root: Path) -> float:
    """`worktrees.install_state_retention_days` from the data root's config.yaml (a two-key
    lookup pm reads by hand: it has no YAML parser)."""
    try:
        text = (root / "config.yaml").read_text(encoding="utf-8-sig")
    except OSError:
        return 14.0
    match = re.search(r"^worktrees:\s*\n((?:[ \t]+.*\n?|\s*\n)*)", text, re.MULTILINE)
    if match:
        value = re.search(r"^[ \t]+install_state_retention_days:\s*([0-9.]+)\s*(?:#.*)?$", match[1], re.MULTILINE)
        if value:
            return float(value[1])
    return 14.0


def _checkout_of(state_dir: Path) -> Path | None:
    found = read_state(state_dir / "state.json", InstallState.parse)
    if isinstance(found, InstallState) and found.checkout:
        return Path(found.checkout)
    try:  # an install main made and this pm never ran in
        return Path((state_dir / "inputs" / ".project-root").read_text(encoding="utf-8-sig").strip())
    except OSError:
        return None


def _last_used(state_dir: Path) -> float:
    paths = [state_dir / "state.json", *state_dir.glob("*/leases/*.lock"), state_dir / "inputs",
             state_dir / "facts.json", *state_dir.glob("leases/*/*")]
    times = [0.0]
    for path in paths:
        with contextlib.suppress(OSError):
            times.append(path.lstat().st_mtime)
    return max(times)


def _orphan(state_dir: Path, root: Path, retention: float, now: float) -> bool:
    checkout = _checkout_of(state_dir)
    if checkout is None or (checkout / "pyproject.toml").exists() or lock_is_held(state_dir / "install.lock"):
        return False
    if checkout.is_relative_to(root) or (checkout.parent.name == ".worktrees" and checkout.parent.is_dir()):
        return True
    return now - _last_used(state_dir) > retention * _DAY


def collect(layout: Layout, *, say: Callable[[str], None]) -> GcReport:
    report = GcReport()
    now = time.time()
    retention = retention_days(layout.root)
    installs = sorted(layout.installs.iterdir()) if layout.installs.is_dir() else []
    for state_dir in installs:
        orphan = state_dir.is_dir() and state_dir != layout.state and _orphan(state_dir, layout.root, retention, now)
        if orphan and remove_tree(state_dir):
            report.install_states += 1
    families = [d / name for d in installs if d.is_dir() for name in ("venv", "test-environment")]
    sides = layout.home / "environments"
    families += sorted(d for d in sides.iterdir() if d.is_dir()) if sides.is_dir() else []
    for root in families:
        if root.is_dir():
            outcome = Family(root).collect(now=now)
            report.generations += len(outcome.removed)
            report.leased.extend(outcome.leased)
    for state_dir in installs:
        if state_dir.is_dir():
            if not lock_is_held(state_dir / "install.lock"):
                empty_trash(state_dir)
            for removed in collect_legacy(state_dir):
                if removed.startswith("pm-runtime/"):
                    report.runtimes += 1
                else:
                    report.generations += 1
    store = Store(layout.store)
    if layout.store.is_dir():
        with store.lock() as lease:
            convert_store(store, lease, layout.installs)  # main's records first: never judge without them
            outcome = store.collect(lease, _live_users)
        for name in outcome.removed:
            say(f"removing {name}")
        report.store_removed, report.store_kept = list(outcome.removed), outcome.kept
    return report


def _live_users(entry: EntryRecord) -> frozenset[str]:
    """The users that still reference *entry*: a user mid-install (its lock held) keeps every
    entry it is recorded on; otherwise its state must name the entry. An unreadable state keeps
    its references (never delete on a guess)."""
    live = set()
    for user in entry.users:
        state_dir = Path(user)
        if not state_dir.is_dir():
            continue
        if lock_is_held(state_dir / "install.lock"):
            live.add(user)
            continue
        found = read_state(state_dir / "state.json", InstallState.parse)
        if isinstance(found, Corrupt) or (isinstance(found, Missing) and (state_dir / "facts.json").exists()):
            live.add(user)  # unreadable, or main's install not yet taken over
        elif isinstance(found, InstallState) and entry.name in found.tools.values():
            live.add(user)
    return frozenset(live)
