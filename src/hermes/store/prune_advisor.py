"""A low-space reminder can use a cached estimate without scanning messages on startup."""

import contextlib
import shutil
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermes.core import fs
from hermes.core.config import retention as preferences
from hermes.core.config.store import Unreadable
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.scalars import parse_float, parse_int
from hermes.store import queries, retention
from hermes.store.session_dump import SessionMatch

_GIB = 1024 ** 3
_DAY = 86400
_CACHE = ".auto_prune_estimate.json"


@dataclass(frozen=True, slots=True)
class Disk:
    size: int
    free: int
    total: int

    @property
    def low(self) -> bool:
        return self.total > 0 and (self.free < 2 * _GIB or (self.free < 20 * _GIB and self.free * 10 < self.total))


def disk(home: Path) -> Disk | None:
    try:
        size = (home / "state.db").stat().st_size
        usage = shutil.disk_usage(home)
    except OSError:
        return None
    return Disk(size, usage.free, usage.total)


def size(value: int) -> str:
    return f"{value / _GIB:.1f} GB" if value >= _GIB else f"{value / 1024 ** 2:.0f} MB"


@dataclass(frozen=True, slots=True)
class Advice:
    disk: Disk
    days: int
    prunable: int
    total: int
    reclaim: int

    def lines(self) -> tuple[str, ...]:
        snap = self.disk
        text = [
            f"Low disk space: {size(snap.free)} free of {size(snap.total)}. "
            f"Your session history (state.db) uses {size(snap.size)}.",
            "Auto-prune is off. Turning it on deletes ended sessions inactive for more than "
            f"{self.days} days, including archived sessions. Pinned chats are kept.",
        ]
        if not self.prunable:
            text.append("No history is eligible for pruning. Something else is filling this disk.")
        else:
            lifted = Disk(snap.size - self.reclaim, snap.free + self.reclaim, snap.total)
            amount = f"about {size(self.reclaim)} of history ({self.prunable} of {self.total} sessions)"
            if self.reclaim < _GIB and lifted.low:
                text.append(f"Pruning would remove only {amount}, which will not fix this disk on its own.")
            else:
                text.append(f"Pruning would remove {amount}.")
            text.append("Deleted history frees space inside state.db. To give it back to the disk, run "
                        "`hermes sessions optimize` with other Hermes windows closed.")
        text.append("/autoprune on to enable, /autoprune off to keep everything (never asked again), "
                    "/autoprune later to be reminded in a week.")
        return tuple(text)


def _read(home: Path) -> dict[str, object]:
    raw = fs.read_json(home / _CACHE, follow_symlinks=False)
    return raw if isinstance(raw, dict) else {}


def _cached(data: Mapping[str, object], snap: Disk, days: int) -> Advice | None:
    entry = data.get("advice")
    if not isinstance(entry, dict) or parse_int(entry.get("retention_days"), -1) != days:
        return None
    base, reclaim, eligible, total = (parse_int(entry.get(key), -1) for key in
                                      ("db_bytes", "reclaim_bytes", "prunable", "total"))
    if base <= 0 or not 0 <= reclaim <= base or not 0 <= eligible <= total:
        return None
    return Advice(snap, days, eligible, total, reclaim * snap.size // base)


def _measure(home: Path, snap: Disk, days: int, now: float, data: dict[str, object]) -> Advice:
    """Only the background refresh touches SQLite. Never upgrade or copy a low-space store."""
    path = (home / "state.db").absolute()
    age = now - parse_float(data.get("total_bytes_at"), 0)
    base = parse_int(data.get("total_at_db_bytes"), 0)
    total = parse_int(data.get("total_bytes"), 0)
    match = SessionMatch(last_active_before=now - days * _DAY)
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0.1)
    with contextlib.closing(db), queries.snapshot(db):
        estimate = retention.estimate(db, match)
        if base > 0 and total > 0 and 0 <= age <= 7 * _DAY:
            total = total * snap.size // base
        else:
            total = retention.total_bytes(db)
            data.update(total_bytes=total, total_bytes_at=now, total_at_db_bytes=snap.size)
    eligible = estimate.prunable_bytes
    reclaim = snap.size * eligible // max(total, eligible, 1)
    return Advice(snap, days, estimate.prunable_sessions, estimate.total_sessions, reclaim)


@dataclass(frozen=True, slots=True)
class Offer:
    owner: ProfileOwner
    environ: Mapping[str, str] = field(repr=False)
    disk: Disk
    days: int
    cached: Advice | None
    stale: bool

    def refresh(self) -> Advice | None:
        """Recheck after the potentially long scan. An old worker cannot publish into a new profile."""
        home = self.owner.path
        try:
            self.owner.check()
            current = offer(home, self.environ)
            if not current or current.days != self.days:
                return None
            now = time.time()
            data = _read(home)
            result = _measure(home, current.disk, self.days, now, data)
            again = offer(home, self.environ)
            if not again or again.days != self.days:
                return None
            data.update(advice_at=now, advice=dict(
                retention_days=self.days, db_bytes=result.disk.size, prunable=result.prunable,
                total=result.total, reclaim_bytes=result.reclaim))
            self.owner.check()
            with contextlib.suppress(OSError):
                fs.write_json(home / _CACHE, data, mode=0o600, follow_symlinks=False)
            return result
        except (OSError, ValueError, sqlite3.Error, Unreadable):
            return None


def offer(home: Path, environ: Mapping[str, str]) -> Offer | None:
    """Fast startup path. An old estimate is still useful to people who rarely launch Hermes."""
    snap = disk(home)
    if not snap or not snap.low or environ.get("HERMES_IGNORE_USER_CONFIG") == "1":
        return None
    owner = ProfileOwner.bind(home)
    now = time.time()
    try:
        owner.check()
        current = preferences.choice(home, environ)
        if current.origin is not preferences.Origin.DEFAULT or preferences.snoozed(home, now):
            return None
        current.validate()
        data = _read(home)
        cached = _cached(data, snap, current.days)
        age = now - parse_float(data.get("advice_at"), 0)
        return Offer(owner, environ, snap, current.days, cached, cached is None or not 0 <= age <= _DAY)
    except (OSError, Unreadable, ValueError):
        return None
