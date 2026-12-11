"""Exactly-once delivery of a notification that starts a turn (NT4, `notes/plans/notices.md` rule 5).

A delegation's result is delivered by storing its row in the conversation. The ledger row moves
PENDING -> HELD(claimant) -> DELIVERED: hold it, store the row, settle it. Every crash point lands
in a state the next claimant resolves without a second row:
- dead before storing: the hold goes stale, the next claimant takes it and stores the row once;
- dead after storing, before settling: the next claimant finds the row (by kind and ref) and only
  settles;
- a live claimant elsewhere (another process on the profile): its hold is not stale, nobody else
  stores.
"""
from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from hermes.agent.notices import Kind, Notice, parse
from hermes.core import proc
from hermes.store.delegations import DelegationLedger

STALE_AFTER = 600.0   # a hold this old is taken over even when its claimant's liveness cannot be told


@dataclass(frozen=True, slots=True)
class Claimant:
    """Who holds one delivery attempt: this process (recognisable after a restart) and a nonce, so
    two attempts in one process never mistake each other's hold for their own."""

    token: str

    @classmethod
    def here(cls) -> Claimant:
        return cls(json.dumps({"process": proc.ProcessId.current().to_json(), "at": time.time(),
                               "attempt": secrets.token_hex(8)}))

    @staticmethod
    def stale(token: str) -> bool:
        try:
            held = json.loads(token)
            recorded = proc.ProcessId.parse(held["process"])
            at = float(held["at"])
        except (ValueError, KeyError, TypeError):
            return True   # not a hold this tree wrote: nobody can be waiting on it
        return time.time() - at > STALE_AFTER or proc.verdict(recorded) is proc.Verdict.OTHER


def legacy_frame(ref: str) -> str:
    """How `main` stored a delivered delegation result (its row opened with this)."""
    return f"[ASYNC DELEGATION BATCH COMPLETE — {ref}]"


def stored(notice: Notice, rows: Iterable[tuple[str, str]]) -> bool:
    """A user row among *rows* (`(role, content)`) already holds *notice* (same kind and ref)."""
    for role, content in rows:
        if role != "user" or not content:
            continue
        held = parse(content)
        if held is not None and held.kind is notice.kind and held.ref == notice.ref:
            return True
        if notice.kind is Kind.DELEGATION and notice.ref and content.startswith(legacy_frame(notice.ref)):
            return True
    return False


def deliver[T](ledger: DelegationLedger, notice: Notice, claimant: Claimant, *,
            in_transcript: Callable[[Notice], bool], run: Callable[[Notice], T]) -> T | None:
    """Run *notice* as a turn (*run* stores its row first) unless someone else holds it or it is
    already in the conversation. None when nothing ran."""
    ref = notice.ref
    if ref is None or not ledger.hold(ref, claimant.token, stale=Claimant.stale):
        return None
    if in_transcript(notice):
        ledger.settle(ref)
        return None
    try:
        result = run(notice)
    except Exception:   # the turn failed in this process; a dead process runs nothing more
        if in_transcript(notice):
            ledger.settle(ref)
        else:
            ledger.release(ref, claimant.token)
        raise
    ledger.settle(ref)
    return result
