"""The emergency stop (`hermes pause`) as files: `<home>/ESTOP` while paused, seen from a profile home and
from the root.

`hermes pause` writes the sentinel in the home it runs for; every reader checks that home and the root
(ad08a5813c: a profile's gateway must honour an operator's root pause). The body is optional JSON
`{"engaged_at", "reason"}`; any file there, even empty or unreadable, means paused, and a sentinel that
cannot be checked counts as paused too (fail safe: `touch ~/.hermes/ESTOP` stops new work).
"""

import contextlib
import datetime
import json
import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core import fs

if TYPE_CHECKING:
    from hermes.core.home import Home

NAME = "ESTOP"


@dataclass(frozen=True, slots=True)
class Paused:
    reason: str | None
    engaged_at: str | None


@dataclass(frozen=True, slots=True)
class Estop:
    """*home*'s sentinel first, then the root's when it is another directory."""

    home: Path
    root: Path

    @classmethod
    def of(cls, home: Home) -> Estop:
        return cls(Path(home.path), Path(home.root))

    @property
    def sentinel(self) -> Path:
        """Where `engage` writes."""
        return self.home / NAME

    def _candidates(self) -> list[Path]:
        root = self.root / NAME
        try:
            distinct = root.resolve() != self.sentinel.resolve()
        except OSError:
            distinct = root != self.sentinel
        return [self.sentinel, root] if distinct else [self.sentinel]

    def paused(self) -> bool:
        return self.state() is not None

    def state(self) -> Paused | None:
        """None when no sentinel is there; the first one found otherwise (its reason, if readable)."""
        for path in self._candidates():
            try:
                os.stat(path)   # not `Path.exists`: it answers False for a file it may not look at
            except FileNotFoundError, NotADirectoryError:
                continue
            except OSError:
                return Paused(None, None)
            return _parse(path)
        return None

    def engage(self, reason: str | None, now: datetime.datetime | None = None) -> Path:
        """Write the sentinel (again: a new reason replaces the old). A failed write still leaves a
        file when one can be made, since an empty sentinel pauses too."""
        stamp = (now or datetime.datetime.now(datetime.UTC)).isoformat()
        body = json.dumps({"engaged_at": stamp, "reason": reason or None}, indent=2) + "\n"
        try:
            self.home.mkdir(parents=True, exist_ok=True)
            fs.atomic_write(self.sentinel, body)
        except OSError:
            with contextlib.suppress(OSError):
                self.sentinel.touch(exist_ok=True)
        return self.sentinel

    def lift(self) -> bool:
        """Remove every sentinel this home sees; False when there was none."""
        lifted = False
        for path in self._candidates():
            try:
                path.unlink()
                lifted = True
            except OSError:
                continue
        return lifted


def _parse(path: Path) -> Paused:
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError, ValueError:
        return Paused(None, None)
    if not isinstance(raw, dict):
        return Paused(None, None)
    reason, engaged = raw.get("reason"), raw.get("engaged_at")
    return Paused(str(reason) if reason else None, str(engaged) if engaged else None)


def paused_reply(estop: Estop) -> str | None:
    """What a held gateway turn answers (`main`'s text), or None when not paused."""
    state = estop.state()
    if state is None:
        return None
    tag = f" ({state.reason})" if state.reason else ""
    return f"⏸️ Hermes is paused{tag}. New work is on hold; run `hermes resume` to pick things back up."


@dataclass
class Gate:
    """One dispatcher's check before it starts new work (cron tick, kanban dispatch, a fired cron
    webhook): `held()` is True while paused, and says so in *log* once per engagement."""

    estop: Estop
    component: str
    log: logging.Logger
    _told: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def held(self) -> bool:
        state = self.estop.state()
        with self._lock:
            first, self._told = state is not None and not self._told, state is not None
        if first and state is not None:
            suffix = f" (reason: {state.reason})" if state.reason else ""
            self.log.info(
                "%s dispatch paused by global emergency stop%s — remove with `hermes resume` (%s)",
                self.component,
                suffix,
                self.estop.sentinel,
            )
        return state is not None
