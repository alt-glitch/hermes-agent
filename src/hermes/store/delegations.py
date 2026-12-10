"""The delegation ledger in `state.db` (`async_delegations`): one row per background delegation,
so its result reaches the parent conversation exactly once.

A row is `running` from dispatch, then `completed` with its result (whatever the outcome:
answered, failed, interrupted, timed out). Delivery is a separate column, `pending` until one
claimer flips it to `delivered` in a single compare-and-set; offers are reads, delivery is the
write. Any number of claimers (two hosts, a sweep after a restart) race on that one update and
exactly one wins, so a completion is never delivered twice and never lost: until it is claimed it
stays pending and the next claim finds it.
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.store.db import Database


@dataclass(frozen=True, slots=True)
class Completion:
    delegation_id: str
    origin_session: str
    result: Mapping[str, Any]
    completed_at: float


class DelegationLedger:
    def __init__(self, db: Database) -> None:
        self.db = db

    def dispatch(self, delegation_id: str, origin_session: str, task: Mapping[str, Any], *,
                 parent_session_id: str | None = None, owner_pid: int | None = None) -> None:
        now = time.time()

        def change(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO async_delegations (delegation_id, origin_session, origin_session_id, parent_session_id,"
                " state, dispatched_at, updated_at, task_json, owner_pid) VALUES (?, ?, ?, ?, 'running', ?, ?, ?, ?)",
                (delegation_id, origin_session, origin_session, parent_session_id, now, now,
                 json.dumps(task, ensure_ascii=False), owner_pid))

        self.db.write(change)

    def complete(self, delegation_id: str, result: Mapping[str, Any]) -> bool:
        """Record the result once; False when the row is unknown or already completed (a late second
        report changes nothing)."""
        now = time.time()

        def change(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "UPDATE async_delegations SET state = 'completed', completed_at = ?, updated_at = ?, result_json = ?"
                " WHERE delegation_id = ? AND state = 'running'",
                (now, now, json.dumps(result, ensure_ascii=False), delegation_id))
            return cursor.rowcount == 1

        return self.db.write(change)

    def pending(self, origin_session: str) -> list[str]:
        """Completed, not yet delivered, oldest first (an offer: reading claims nothing)."""
        return self.db.read(lambda conn: [i for (i,) in conn.execute(
            "SELECT delegation_id FROM async_delegations WHERE origin_session = ? AND state = 'completed'"
            " AND delivery_state = 'pending' ORDER BY completed_at, delegation_id", (origin_session,))])

    def claim(self, delegation_id: str) -> Completion | None:
        """Deliver one completion: the single caller whose update flips it from pending gets it."""
        now = time.time()

        def change(conn: sqlite3.Connection) -> Completion | None:
            cursor = conn.execute(
                "UPDATE async_delegations SET delivery_state = 'delivered', delivered_at = ?, updated_at = ?,"
                " delivery_attempts = delivery_attempts + 1 WHERE delegation_id = ? AND state = 'completed'"
                " AND delivery_state = 'pending'", (now, now, delegation_id))
            if cursor.rowcount != 1:
                return None
            origin, result, completed = conn.execute(
                "SELECT origin_session, result_json, completed_at FROM async_delegations WHERE delegation_id = ?",
                (delegation_id,)).fetchone()
            return Completion(delegation_id, origin, json.loads(result or "{}"), completed or now)

        return self.db.write(change)

    def claim_all(self, origin_session: str) -> list[Completion]:
        return [c for i in self.pending(origin_session) if (c := self.claim(i)) is not None]

    def orphaned(self, live_pids: frozenset[int]) -> list[str]:
        """Running rows whose owner process is gone: their children died with it."""
        return self.db.read(lambda conn: [i for i, pid in conn.execute(
            "SELECT delegation_id, owner_pid FROM async_delegations WHERE state = 'running'") if pid not in live_pids])
