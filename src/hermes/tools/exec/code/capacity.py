"""Bound idle Python sessions per profile, independently for local and remote kernels.

Only the conversation owns its kernel. The capacity limit observes weak references to
owners and can retire an idle one. It never hands another conversation the interpreter.
"""

import threading
import time
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from typing import Protocol
from weakref import WeakSet

from hermes.core.units import Seconds


class Closeable(Protocol):
    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class Limits:
    maximum: int
    idle: Seconds


@dataclass(slots=True, weakref_slot=True, eq=False)
class Owner[T: Closeable]:
    profile: str
    pinned: bool
    current: T | None = None
    lost: bool = False
    last_used: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def discard(self) -> None:
        """Called with this owner's lock held."""
        old, self.current = self.current, None
        if old is not None:
            old.close()

    def close(self) -> None:
        with self.lock:
            self.discard()


class Capacity[T: Closeable]:
    def __init__(self) -> None:
        self._live: WeakSet[Owner[T]] = WeakSet()
        self._guard = threading.Lock()

    @contextmanager
    def attach(self, owner: Owner[T], limits: Limits) -> Generator[None]:
        """Serialize cells of one owner. Never take a blocking owner lock under the registry lock."""
        with owner.lock:
            if owner.current is not None and time.monotonic() - owner.last_used > limits.idle:
                owner.lost = True
                owner.discard()
            try:
                yield
            finally:
                owner.last_used = time.monotonic()
                self._trim(owner, limits)

    def _trim(self, keep: Owner[T], limits: Limits) -> None:
        """Sweep after the cell, so a backend that cannot detach never displaces another session."""
        # LIFO teardown can wait for a remote backend. Exit the registry lock first.
        with ExitStack() as retiring, self._guard:
            if keep.current is None:
                self._live.discard(keep)
            else:
                self._live.add(keep)
            peers = sorted((slot for slot in self._live if slot.profile == keep.profile and slot.current is not None),
                           key=lambda slot: slot.last_used)
            excess = sum(not slot.pinned for slot in peers) - limits.maximum
            for slot in peers:
                expired = keep.last_used - slot.last_used > limits.idle
                if slot is keep or (not expired and (slot.pinned or excess <= 0)):
                    continue
                if slot.lock.acquire(blocking=False):
                    retiring.callback(slot.lock.release)
                    self._live.discard(slot)
                    slot.lost = True
                    retiring.callback(slot.discard)
                    excess -= int(not slot.pinned)
