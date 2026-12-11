"""`ObligationLedger`: the one record of restart debts (formal `pm_obligation`, PM-05).

An append-only JSON-lines file under a kernel lock. A row names a service (a gateway's id) and
one incarnation of it (`ProcessId`). Per (service, incarnation) the rows can only move

    intent -> accepted -> done        (owed from `accepted` until a successor is recorded)
    intent -> void                    (never accepted, and the update that asked is gone)

`accepted` is written by the service itself, while the updater's lease is held; `void` only once
that lease is free; `done` only names a successor that started after the incarnation it replaces.
Nothing else closes an entry: a timeout, a cancel or a crash writes nothing, so the debt stays
visible to the next launch.
"""

from __future__ import annotations

import enum
import json
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pm.disk.fs import lock_is_held, locked
from pm.disk.proc import ProcessId


class Phase(enum.StrEnum):
    INTENT = "intent"
    ACCEPTED = "accepted"
    VOID = "void"
    DONE = "done"


_NEXT: Mapping[Phase | None, frozenset[Phase]] = {
    None: frozenset({Phase.INTENT}),
    Phase.INTENT: frozenset({Phase.ACCEPTED, Phase.VOID}),
    Phase.ACCEPTED: frozenset({Phase.DONE}),
    Phase.VOID: frozenset(),
    Phase.DONE: frozenset(),
}


class LedgerRefused(RuntimeError):
    """A row the ledger's rules do not allow."""


@dataclass(frozen=True, slots=True)
class Obligation:
    service: str
    incarnation: ProcessId
    phase: Phase
    recipe: Mapping[str, Any] = field(default_factory=dict)
    successor: ProcessId | None = None


class ObligationLedger:
    def __init__(self, path: Path, update_lock: Path) -> None:
        self.path = path
        self.update_lock = update_lock  # the updater's lease file: held while an update can still ask

    def entries(self) -> dict[tuple[str, ProcessId], Obligation]:
        found: dict[tuple[str, ProcessId], Obligation] = {}
        for row in self._rows():
            key = (row["service"], ProcessId.parse(row["incarnation"]))
            before = found.get(key)
            phase = Phase(row["phase"])
            if phase not in _NEXT[before.phase if before else None]:
                continue  # a row that does not follow the rules is not evidence of anything
            successor = ProcessId.parse(row["successor"]) if row.get("successor") else None
            found[key] = Obligation(key[0], key[1], phase, row.get("recipe") or (before.recipe if before else {}),
                                    successor)
        return found

    def owed(self) -> list[Obligation]:
        return [o for o in self.entries().values() if o.phase is Phase.ACCEPTED]

    def intend(self, service: str, incarnation: ProcessId, recipe: Mapping[str, Any]) -> None:
        self._append(service, incarnation, Phase.INTENT, recipe=dict(recipe))

    def accept(self, service: str, incarnation: ProcessId) -> None:
        if not lock_is_held(self.update_lock):
            raise LedgerRefused("the update that asked is gone; there is nothing to accept")
        self._append(service, incarnation, Phase.ACCEPTED)

    def void(self, service: str, incarnation: ProcessId) -> None:
        if lock_is_held(self.update_lock):
            raise LedgerRefused("an update still holds its lease; it may yet be accepted")
        self._append(service, incarnation, Phase.VOID)

    def discharge(self, service: str, incarnation: ProcessId, successor: ProcessId, generation: str) -> None:
        if not successor.succeeds(incarnation):
            raise LedgerRefused(f"{successor} did not start after {incarnation}")
        if not successor.running():
            raise LedgerRefused(f"{successor} is not running")
        self._append(service, incarnation, Phase.DONE, successor=successor, generation=generation)

    def _append(self, service: str, incarnation: ProcessId, phase: Phase, **extra: Any) -> None:
        with locked(self.path.with_name(self.path.name + ".lock")):
            current = self.entries().get((service, incarnation))
            if phase not in _NEXT[current.phase if current else None]:
                raise LedgerRefused(f"{service} {incarnation}: {current.phase if current else 'nothing'} -> {phase}")
            row = {"service": service, "incarnation": incarnation.to_json(), "phase": phase.value}
            row.update({k: (v.to_json() if isinstance(v, ProcessId) else v) for k, v in extra.items()})
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())

    def _rows(self) -> Iterator[dict[str, Any]]:
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return
        for line in raw.decode("utf-8-sig", "replace").splitlines():
            try:
                row = json.loads(line)
                if isinstance(row, dict) and isinstance(row.get("service"), str):
                    ProcessId.parse(row["incarnation"])
                    Phase(row["phase"])
                    yield row
            except (ValueError, KeyError, TypeError):
                continue  # a torn last line from a crash mid-append
