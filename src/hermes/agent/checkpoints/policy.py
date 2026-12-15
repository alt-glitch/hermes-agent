"""When snapshots are taken: `CheckpointPolicy` (the `checkpoints:` config section) and `Snapshots`,
the `hermes.tools.Mutations` watch a session gives its tools.

A project is snapshotted before the first change of each model response that touches it (as
`main`: its dedup resets before every model request, so each response's edits restore alone), by
`write_file` and `patch` (the project the file belongs to) and by a `terminal` command that looks
destructive (the directory it runs in). A snapshot that finds nothing changed is skipped.
"""

import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.agent.checkpoints.limits import Limits
from hermes.agent.events import Event, EventSink, MessageStarted
from hermes.core.scalars import parse_bool, parse_int
from hermes.tools import Mutation

if TYPE_CHECKING:
    from hermes.agent.checkpoints.store import CheckpointStore
    from hermes.core.config.store import Config
    from hermes.core.home import Home

_DESTRUCTIVE = re.compile(r"""(?:^|\s|&&|\|\||;|`)(?:
    rm\s|rmdir\s|cp\s|install\s|mv\s|sed\s+-i|truncate\s|dd\s|shred\s|git\s+(?:reset|clean|checkout)\s
)""", re.VERBOSE)
_OVERWRITE = re.compile(r"[^>]>[^>]|^>[^>]")   # `>` but not `>>`


def destructive(command: str) -> bool:
    """`main`'s heuristic for a command that may change or delete files."""
    return bool(command) and bool(_DESTRUCTIVE.search(command) or _OVERWRITE.search(command))


@dataclass(frozen=True, slots=True)
class CheckpointPolicy:
    enabled: bool = False
    limits: Limits = field(default_factory=Limits)
    auto_prune: bool = True
    retention_days: int = 7
    min_interval_hours: int = 24

    @classmethod
    def from_config(cls, config: Config, *, flag: bool = False) -> CheckpointPolicy:
        """The `checkpoints:` section (the old `checkpoints: true` form too); *flag* is
        `--checkpoints`, which turns them on whatever the config says."""
        raw = config.get("checkpoints")
        section: Mapping[str, Any] = {"enabled": raw} if isinstance(raw, bool) else raw if isinstance(raw, Mapping) \
            else {}
        return cls(
            enabled=flag or parse_bool(section.get("enabled"), False),
            limits=Limits(max_snapshots=max(1, parse_int(section.get("max_snapshots"), 20)),
                          max_total_size_mb=max(0, parse_int(section.get("max_total_size_mb"), 500)),
                          max_file_size_mb=max(0, parse_int(section.get("max_file_size_mb"), 10))),
            auto_prune=parse_bool(section.get("auto_prune"), True),
            retention_days=parse_int(section.get("retention_days"), 7),
            min_interval_hours=parse_int(section.get("min_interval_hours"), 24))


class Snapshots:
    """One conversation's watch: snapshots before changes, and notes what the agent wrote. Safe to call from
    the parallel calls of one segment: its store operations run one at a time."""

    def __init__(self, store: CheckpointStore) -> None:
        self.store = store
        self._lock = threading.Lock()
        self._done: set[Path] = set()

    @classmethod
    def of(cls, home: Home, environ: Mapping[str, str], policy: CheckpointPolicy) -> Snapshots | None:
        if not policy.enabled:
            return None
        from hermes.agent.checkpoints.store import CheckpointStore

        return cls(CheckpointStore.of(home, environ, policy.limits))

    def new_response(self) -> None:
        """A model request is going out: its response may snapshot each project once more."""
        with self._lock:
            self._done.clear()

    def before(self, mutation: Mutation) -> None:
        if mutation.tool == "terminal" and not destructive(mutation.command):
            return
        try:
            work = mutation.path.expanduser().resolve() if mutation.tool == "terminal" \
                else self.store.owner(mutation.path)
        except (OSError, RuntimeError):
            return
        reason = f"before terminal: {mutation.command[:60]}" if mutation.tool == "terminal" \
            else f"before {mutation.tool}"
        if self.store.too_broad(work):
            return
        # Held through the snapshot: a sibling write of the same parallel segment waits until the project's
        # snapshot exists, so the snapshot never holds that sibling's change (main takes every snapshot before
        # its batch starts).
        with self._lock:
            if work in self._done:
                return
            self._done.add(work)
            self.store.take(work, reason)

    def landed(self, path: Path) -> None:
        # One at a time: the store lock refuses at once when held, so a parallel sibling's ledger entry would be
        # lost (main records every landed write on the agent's thread after its batch).
        with self._lock:
            self.store.record_write(path)

    def watching(self, sink: EventSink) -> EventSink:
        """*sink*, with each `MessageStarted` first starting a new response here."""

        def emit(event: Event) -> None:
            if isinstance(event, MessageStarted):
                self.new_response()
            sink(event)

        return emit
