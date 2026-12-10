"""Tool-call id projection for one request.

A stored call carries a bag of spellings (``id``, ``call_id``, ``response_item_id``, ``call|fc``
composites, ids a provider rewrote), and the same id recurs across turns (``terminal:0``). Each
wire encoder used to derive "same call" with its own rule and to make ids valid with a lossy map,
so two calls could share a wire id and a result could name the wrong call (AC1).

``WireCallIds`` is the one rule. Every call gets a wire id no other call in the request has: the
encoder's ``valid`` form of its id when free, else ``<id>_dup<n>`` with the first free ``n``. A
result answers a call of the latest assistant turn only, and among those the strongest name match
wins: the result's raw id against the call's stored spellings beats a composite part, which beats
a legacy derived form; ties go to call order. The stored history is never touched.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence

Names = Sequence[Iterable[str]]


class WireCallIds:
    def __init__(self, valid: Callable[[str], str]) -> None:
        self._valid = valid
        self._issued: set[str] = set()
        self._answered: set[str] = set()
        self._open: list[tuple[str, tuple[frozenset[str], ...]]] = []

    def turn(self) -> None:
        """An assistant turn starts: earlier unanswered calls can no longer be answered."""
        self._open = []

    def call(self, raw: str, names: Names) -> str:
        """Issue the wire id for a call whose id is ``raw``; ``names`` are its spellings by strength."""
        wire = self.fresh(raw)
        self._open.append((wire, tuple(frozenset(tier) for tier in names)))
        return wire

    def fresh(self, raw: str) -> str:
        """A wire id for ``raw`` that no call or result in this request has used."""
        base = self._valid(raw)
        wire, n = base, 0
        while wire in self._issued:
            n += 1
            wire = self._valid(f"{base}_dup{n}")
        self._issued.add(wire)
        return wire

    def result(self, keys: Sequence[str | None]) -> str | None:
        """The wire id of the open call a result answers (``keys``: its spellings by strength),
        consumed so no second result can take it; None when no open call carries any key."""
        best: tuple[int, int, int] | None = None
        for key_rank, key in enumerate(keys):
            if key is None:
                continue
            for pos, (_, tiers) in enumerate(self._open):
                tier = next((t for t, names in enumerate(tiers) if key in names), None)
                if tier is not None and (best is None or (key_rank, tier, pos) < best):
                    best = (key_rank, tier, pos)
        if best is None:
            return None
        wire = self._open.pop(best[2])[0]
        self._answered.add(wire)
        return wire

    def answered(self, raw: str) -> bool:
        """True when a call whose wire id is ``valid(raw)`` already has its result."""
        return self._valid(raw) in self._answered
