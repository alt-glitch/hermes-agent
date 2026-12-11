"""The delegation ledger in `state.db` (`async_delegations`): one row per background delegation,
so its result reaches the parent conversation exactly once.

A row is `running` from dispatch, then terminal with its result: `completed`, or the unit's
outcome when it was not a clean finish (`error`, `interrupted`, `unknown` for one recovered after
its owner died). Delivery is a separate column, `pending` until one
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


@dataclass(frozen=True, slots=True)
class Running:
    delegation_id: str
    origin_session: str
    owner_pid: int | None
    owner_started_at: int | None
    dispatched_at: float
    task: Mapping[str, Any]
    partial: Mapping[str, Any]


class DelegationLedger:
    def __init__(self, db: Database) -> None:
        self.db = db

    def dispatch(self, delegation_id: str, origin_session: str, task: Mapping[str, Any], *,
                 parent_session_id: str | None = None, owner_pid: int | None = None,
                 owner_started_at: int | None = None) -> None:
        now = time.time()

        def change(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO async_delegations (delegation_id, origin_session, origin_session_id, parent_session_id,"
                " state, dispatched_at, updated_at, task_json, owner_pid, owner_started_at)"
                " VALUES (?, ?, ?, ?, 'running', ?, ?, ?, ?, ?)",
                (delegation_id, origin_session, origin_session, parent_session_id, now, now,
                 json.dumps(task, ensure_ascii=False), owner_pid, owner_started_at))

        self.db.write(change)

    def complete(self, delegation_id: str, result: Mapping[str, Any], state: str = "completed") -> bool:
        """Record the result once; False when the row is unknown or already terminal (a late second
        report changes nothing). *state* is the unit's outcome, never `running`."""
        if state == "running":
            raise ValueError("a completion cannot leave the row running")
        now = time.time()

        def change(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "UPDATE async_delegations SET state = ?, completed_at = ?, updated_at = ?, result_json = ?"
                " WHERE delegation_id = ? AND state = 'running'",
                (state, now, now, json.dumps(result, ensure_ascii=False), delegation_id))
            return cursor.rowcount == 1

        return self.db.write(change)

    def record_partial(self, delegation_id: str, result: Mapping[str, Any]) -> None:
        """What finished so far, while the row still runs: a recovery after the owner died reports it."""
        def change(conn: sqlite3.Connection) -> None:
            conn.execute("UPDATE async_delegations SET result_json = ?, updated_at = ? WHERE delegation_id = ?"
                         " AND state = 'running'", (json.dumps(result, ensure_ascii=False), time.time(), delegation_id))

        self.db.write(change)

    def running(self) -> list[Running]:
        """Every row still running, with its owner and what it recorded so far."""
        def query(conn: sqlite3.Connection) -> list[Running]:
            rows = conn.execute("SELECT delegation_id, origin_session, owner_pid, owner_started_at, dispatched_at,"
                                " task_json, result_json FROM async_delegations WHERE state = 'running'")
            return [Running(i, origin, pid, started, at, json.loads(task or "{}"), json.loads(result or "{}"))
                    for i, origin, pid, started, at, task, result in rows]

        return self.db.read(query)

    def record_subagent(self, subagent_id: str, state: str, record: Mapping[str, Any], *, owner_pid: int,
                        owner_started_at: int | None, ttl: float) -> None:
        """The child's `resumable_subagents` row: what a later `continue` rebuilds it from."""
        now = time.time()

        def change(conn: sqlite3.Connection) -> None:
            conn.execute(
                "INSERT INTO resumable_subagents (subagent_id, state, pinned, owner_pid, owner_started_at, record_json,"
                " created_at, updated_at, expires_at) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?) ON CONFLICT(subagent_id)"
                " DO UPDATE SET state = excluded.state, owner_pid = excluded.owner_pid, owner_started_at ="
                " excluded.owner_started_at, record_json = excluded.record_json, updated_at = excluded.updated_at,"
                " expires_at = excluded.expires_at",
                (subagent_id, state, owner_pid, owner_started_at, json.dumps(record, ensure_ascii=False), now, now,
                 now + ttl))

        self.db.write(change)

    def subagent(self, subagent_id: str) -> tuple[str, dict[str, Any]] | None:
        """`(state, record)` of a child's row, or None."""
        found = self.db.read(lambda conn: conn.execute(
            "SELECT state, record_json FROM resumable_subagents WHERE subagent_id = ? AND (expires_at IS NULL OR"
            " expires_at > ?)", (subagent_id, time.time())).fetchone())
        return (found[0], json.loads(found[1] or "{}")) if found else None

    def pending(self, origin_session: str) -> list[str]:
        """Completed, not yet delivered, oldest first (an offer: reading claims nothing)."""
        return self.db.read(lambda conn: [i for (i,) in conn.execute(
            "SELECT delegation_id FROM async_delegations WHERE origin_session = ? AND state <> 'running'"
            " AND delivery_state = 'pending' ORDER BY completed_at, delegation_id", (origin_session,))])

    def claim(self, delegation_id: str) -> Completion | None:
        """Deliver one completion: the single caller whose update flips it from pending gets it."""
        now = time.time()

        def change(conn: sqlite3.Connection) -> Completion | None:
            cursor = conn.execute(
                "UPDATE async_delegations SET delivery_state = 'delivered', delivered_at = ?, updated_at = ?,"
                " delivery_attempts = delivery_attempts + 1 WHERE delegation_id = ? AND state <> 'running'"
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
