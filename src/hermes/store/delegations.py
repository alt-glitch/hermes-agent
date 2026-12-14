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

import json
import logging
import math
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any

from hermes.core.delegation import Child, ChildQueued, ChildRunning, ChildTokens, Delegation, finished, stop_by
from hermes.core.ids import SessionId, stored_session_id, tool_call_id
from hermes.core.json import JsonObject, as_array, as_float, as_int, as_object, as_str, parse_json, parse_object
from hermes.core.proc import ProcessId, Verdict, verdict
from hermes.core.redact import Mode, Redactor
from hermes.core.units import epoch_seconds
from hermes.store import lineage
from hermes.store.db import Database

log = logging.getLogger(__name__)


# A pending result older than this (its completion, else its dispatch) is dropped instead of replayed as a turn
# nobody is waiting on any more (`main`'s DELEGATION_REPLAY_MAX_AGE_SECONDS).
REPLAY_MAX_AGE_S = 48 * 3600.0
# Claims a pending result may take without being delivered before it is dropped (`main`'s
# DELEGATION_MAX_DELIVERY_ATTEMPTS): a delivery that keeps failing must not run on every open for ever.
MAX_DELIVERY_ATTEMPTS = 8
# A claim older than this no longer protects a result from being dropped (`main`'s DELEGATION_CLAIM_STALE_SECONDS).
CLAIM_STALE_S = 300.0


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


def _run(tree: Delegation, index: int, outcome: object) -> dict[str, object]:
    child = tree.children[index]
    if isinstance(child.state, ChildQueued | ChildRunning):
        raise ValueError("cannot archive a running child")
    return {"id": tree.id, "mode": tree.mode, "started_at": tree.started_at, "call": tree.call,
            "index": index, "goal": child.goal, "model": child.model, "status": outcome,
            "tokens": asdict(child.tokens), **asdict(child.state)}


def _restore(parent: SessionId, subagent: str, session: SessionId, raw: object) -> Delegation | None:
    """Decode a single finished task. Older records lack the result and cannot attest to an end."""
    run = as_object(raw)
    if not run:
        return None
    call, mode = as_str(run.get("id")), as_str(run.get("mode"))
    goal, index = as_str(run.get("goal")), as_int(run.get("index"))
    if not call or mode not in ("sync", "background") or goal is None or index is None or index < 0:
        return None
    try:
        duration = as_float(run.get("duration_s"))
        started = epoch_seconds(run.get("started_at"))
        at = epoch_seconds(run.get("at"))
        made_by = tool_call_id(run["call"]) if run.get("call") else None
    except (ValueError, OverflowError):
        return None
    if duration is None or duration < 0 or not math.isfinite(duration):
        return None
    end = finished(run.get("status"), run.get("summary"), run.get("error"), at, duration, stop_by(run.get("by")))
    if end.kind != run.get("kind"):
        return None
    child = Child(index=index, goal=goal, model=as_str(run.get("model")), subagent=subagent, session=session, state=end,
                  tokens=_tokens(run.get("tokens")))
    return Delegation(id=call, parent=parent, mode=mode, started_at=started, children=(child,), call=made_by)


def _tokens(raw: object) -> ChildTokens:
    """A run's recorded tokens; nothing for a record kept before they were (or a damaged one)."""
    counts = as_object(raw) or {}
    values = {name: as_int(counts.get(name)) for name in ("input", "output", "cache_read", "reasoning", "calls")}
    return ChildTokens(**{name: value for name, value in values.items() if value is not None and value >= 0})


def _dispatch_link(task: JsonObject, session: str) -> tuple[str, int, str] | None:
    links = as_object(task.get("_children")) or {}
    goals = as_array(task.get("goals")) or []
    indexes = as_array(task["task_indexes"]) if "task_indexes" in task else list(range(len(goals)))
    if not indexes or any(as_int(i) is None for i in indexes) or len(indexes) != len(links):
        return None
    claimed: set[str] = set()
    assigned: set[int] = set()
    match = None
    for key, value in links.items():
        link = as_object(value) or {}
        subagent, index = as_str(link.get("subagent")), as_int(link.get("index"))
        if (not subagent or subagent in claimed or index is None or index in assigned
                or not 0 <= index < len(goals) or index not in indexes):
            return None
        claimed.add(subagent)
        assigned.add(index)
        if key == session and (goal := as_str(goals[index])):
            match = subagent, index, goal
    return match


def _interrupted(conn: sqlite3.Connection, owners: list[str]) -> Iterator[Delegation]:
    """A child closed before its owner's result was saved. Never infer success, claim a
    delivery or grant continuation. Older dispatch records cannot prove the child link."""
    rows = conn.execute("""
        SELECT d.origin_session, d.delegation_id, d.dispatched_at, d.owner_pid, d.owner_started_at,
               d.task_json, s.id, s.model_config, s.model, s.ended_at, m.content,
               count(*) OVER (PARTITION BY s.id)
        FROM async_delegations d
        JOIN sessions p ON p.id = d.origin_session_id
        JOIN json_each(CASE WHEN json_valid(d.task_json) THEN d.task_json END, '$._children') link
        JOIN sessions s ON s.id = link.key AND s.parent_session_id = p.id AND s.source = 'subagent'
        JOIN messages m ON m.id = (SELECT id FROM messages WHERE session_id = s.id AND active = 1
                                   AND timestamp BETWEEN d.dispatched_at AND s.ended_at ORDER BY id DESC LIMIT 1)
        WHERE d.origin_session_id IN (SELECT value FROM json_each(?))
          AND d.origin_session = p.id AND d.parent_session_id = p.id AND d.state IN ('running', 'unknown')
          AND p.started_at <= d.dispatched_at AND s.started_at <= d.dispatched_at
          AND s.end_reason = 'agent_close' AND m.role = 'assistant' AND m.display_kind IS NULL AND m.tool_calls IS NULL
          AND NOT EXISTS (SELECT 1 FROM resumable_subagents WHERE subagent_id =
                          json_extract(CASE WHEN json_valid(s.model_config) THEN s.model_config END, '$._subagent_id'))
        """, (json.dumps(owners),))
    for parent, unit, start, pid, ticks, task_data, session, metadata, model, end, reply, count in rows:
        if count != 1 or not isinstance(unit, str) or not unit:
            continue
        try:
            task, config = parse_object(task_data), parse_object(metadata)
            owner = ProcessId.parse(task.get("_owner"))
            if (owner.pid, owner.start_ticks) != (pid, ticks) or verdict(owner) is not Verdict.OTHER:
                continue
            link = _dispatch_link(task, session)
            if not link or not isinstance(reply, str):
                continue
            subagent, index, goal = link
            if config.get("_delegate_from") != parent or config.get("_subagent_id") != subagent:
                continue
            started, ended = epoch_seconds(start), epoch_seconds(end)
            preview = str(Redactor().redact(reply, Mode(force=True)))[:2048]
            state = finished("interrupted", preview, None, ended, ended - started)
            child = Child(index=index, goal=goal, model=as_str(model), subagent=subagent,
                          session=stored_session_id(session), state=state)
            yield Delegation(id=unit.partition("-")[0], parent=stored_session_id(parent), mode="background",
                             started_at=started, children=(child,))
        except (ValueError, TypeError, KeyError, OverflowError):
            continue


class DelegationLedger:
    def __init__(self, db: Database) -> None:
        self.db = db

    def dispatch(self, delegation_id: str, origin_session: str, task: Mapping[str, Any], *,
                 parent_session_id: str | None = None, owner: ProcessId | None = None) -> None:
        now = time.time()
        owner_pid, owner_started_at = (owner.pid, owner.start_ticks) if owner is not None else (None, None)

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

    def record_subagent(self, subagent_id: str, state: str, record: Mapping[str, Any], *,
                        tree: Delegation, index: int, owner: ProcessId, ttl: float) -> None:
        """A follow-up reuses the session and subagent id. Keep each call's result with the resume record."""
        now = time.time()
        run = _run(tree, index, record.get("outcome"))

        def change(conn: sqlite3.Connection) -> None:
            previous = conn.execute(
                "SELECT record_json FROM resumable_subagents WHERE subagent_id = ? AND json_valid(record_json)",
                (subagent_id,)).fetchone()
            runs = None
            if previous:
                prior = as_object(parse_json(previous[0]))
                if prior and all(prior.get(key) == record[key] for key in ("owners", "session_id")):
                    runs = as_array(prior.get("_runs"))
            saved = {**record, "_runs": [*(runs or ()), run]}
            conn.execute(
                "INSERT INTO resumable_subagents (subagent_id, state, pinned, owner_pid, owner_started_at, record_json,"
                " created_at, updated_at, expires_at) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?) ON CONFLICT(subagent_id)"
                " DO UPDATE SET state = excluded.state, owner_pid = excluded.owner_pid, owner_started_at ="
                " excluded.owner_started_at, record_json = excluded.record_json, updated_at = excluded.updated_at,"
                " expires_at = excluded.expires_at",
                (subagent_id, state, owner.pid, owner.start_ticks, json.dumps(saved, ensure_ascii=False), now, now,
                 now + ttl))

        self.db.write(change)

    def history(self, session: SessionId) -> tuple[Delegation, ...]:
        """Read the conversation's results without claiming delivery or extending permission to continue."""
        def query(conn: sqlite3.Connection) -> tuple[Delegation, ...]:
            owners = lineage.conversation(conn, session)
            # Start at idx_sessions_parent. Don't scan every profile-wide resume record on each chat open.
            rows = conn.execute(
                "SELECT s.parent_session_id, s.id, r.subagent_id, r.record_json FROM sessions s"
                " JOIN resumable_subagents r ON r.subagent_id ="
                " json_extract(CASE WHEN json_valid(s.model_config) THEN s.model_config END, '$._subagent_id')"
                " WHERE s.parent_session_id IN (SELECT value FROM json_each(?))", (json.dumps(owners),))
            groups: dict[str, Delegation] = {}
            for owner, sid, subagent, raw in rows:
                try:
                    record = parse_object(raw)
                    if record.get("owners") != [owner] or record.get("session_id") != sid:
                        continue
                    parent, child = stored_session_id(owner), stored_session_id(sid)
                except ValueError:
                    continue
                for run in as_array(record.get("_runs")) or ():
                    tree = _restore(parent, subagent, child, run)
                    if tree is None:
                        continue
                    if prior := groups.get(tree.id):
                        tree = replace(prior, children=prior.children + tree.children)
                    groups[tree.id] = tree
            for tree in _interrupted(conn, owners):
                if prior := groups.get(tree.id):
                    if prior.parent != tree.parent or any(c.index == tree.children[0].index for c in prior.children):
                        continue
                    tree = replace(prior, children=prior.children + tree.children)
                groups[tree.id] = tree
            return tuple(replace(t, children=tuple(sorted(t.children, key=lambda c: c.index)))
                         for t in sorted(groups.values(), key=lambda t: t.started_at))

        return self.db.read(query)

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

    def offer(self, origin_session: str) -> list[Completion]:
        """Completed results not yet delivered, oldest first, with their results; claims nothing."""
        def query(conn: sqlite3.Connection) -> list[Completion]:
            return [Completion(i, origin, json.loads(result or "{}"), completed or 0.0)
                    for i, origin, result, completed in conn.execute(
                        "SELECT delegation_id, origin_session, result_json, completed_at FROM async_delegations"
                        " WHERE origin_session = ? AND state <> 'running' AND delivery_state = 'pending'"
                        " ORDER BY completed_at, delegation_id", (origin_session,))]
        return self.db.read(query)

    def hold(self, delegation_id: str, claim: str, *, stale: Callable[[str], bool]) -> bool:
        """Take the right to deliver one pending result (`main`'s `delivery_claim`): free, or held by
        a claimant *stale* says is gone. The holder stores the result's row, then `settle`s."""
        now = time.time()

        def change(conn: sqlite3.Connection) -> bool:
            row = conn.execute("SELECT delivery_claim FROM async_delegations WHERE delegation_id = ? AND state <>"
                               " 'running' AND delivery_state = 'pending'", (delegation_id,)).fetchone()
            if row is None or (row[0] is not None and row[0] != claim and not stale(row[0])):
                return False
            return conn.execute(
                "UPDATE async_delegations SET delivery_claim = ?, delivery_claimed_at = ?, updated_at = ?,"
                " delivery_attempts = delivery_attempts + 1 WHERE delegation_id = ? AND delivery_state = 'pending'"
                " AND delivery_claim IS ?", (claim, now, now, delegation_id, row[0])).rowcount == 1
        return self.db.write(change)

    def settle(self, delegation_id: str) -> bool:
        """The held result's row is stored: delivered, for good."""
        now = time.time()
        return self.db.write(lambda conn: conn.execute(
            "UPDATE async_delegations SET delivery_state = 'delivered', delivered_at = ?, updated_at = ?,"
            " delivery_claim = NULL WHERE delegation_id = ? AND delivery_state = 'pending'",
            (now, now, delegation_id)).rowcount == 1)

    def release(self, delegation_id: str, claim: str, *, spent: bool = True) -> None:
        """Nothing was stored: the result is pending again for the next claimant. A claim that was *spent* (its turn
        failed) counts, and the result is dropped once its claims are spent (`main`'s release_delivery); one put
        off before its turn began gives the claim back (`main`'s defer_delivery)."""
        now = time.time()
        if not spent:
            self.db.write(lambda conn: conn.execute(
                "UPDATE async_delegations SET delivery_attempts = MAX(0, delivery_attempts - 1), delivery_claim = NULL,"
                " delivery_claimed_at = NULL, updated_at = ? WHERE delegation_id = ? AND delivery_state = 'pending'"
                " AND delivery_claim = ?", (now, delegation_id, claim)))
            return
        self.db.write(lambda conn: conn.execute(
            "UPDATE async_delegations SET delivery_state = CASE WHEN delivery_attempts >= ? THEN 'dropped'"
            " ELSE delivery_state END, delivery_claim = NULL, delivery_claimed_at = NULL, updated_at = ?"
            " WHERE delegation_id = ? AND delivery_state = 'pending' AND delivery_claim = ?",
            (MAX_DELIVERY_ATTEMPTS, now, delegation_id, claim)))

    def drop_unreplayable(self, origin_session: str, now: float | None = None) -> list[str]:
        """Drop the pending results of *origin_session* no turn should replay any more: completed (else
        dispatched) more than `REPLAY_MAX_AGE_S` ago, or claimed `MAX_DELIVERY_ATTEMPTS` times without being
        delivered. They end `dropped` (`main`'s terminal delivery state); the result stays readable. Returns their
        ids, oldest first."""
        when = time.time() if now is None else now

        def change(conn: sqlite3.Connection) -> list[str]:
            rows = conn.execute(
                "SELECT delegation_id FROM async_delegations WHERE origin_session = ? AND state <> 'running'"
                " AND delivery_state = 'pending' AND (delivery_claim IS NULL OR delivery_claimed_at < ?)"
                " AND (? - COALESCE(NULLIF(completed_at, 0), dispatched_at) > ? OR delivery_attempts >= ?)"
                " ORDER BY completed_at, delegation_id",
                (origin_session, when - CLAIM_STALE_S, when, REPLAY_MAX_AGE_S, MAX_DELIVERY_ATTEMPTS)).fetchall()
            for (delegation_id,) in rows:
                log.warning("background delegation %s: its pending result is older than %.0f h or was claimed %d"
                            " times; dropped, not replayed as a turn (the result stays readable)", delegation_id,
                            REPLAY_MAX_AGE_S / 3600, MAX_DELIVERY_ATTEMPTS)
            conn.executemany("UPDATE async_delegations SET delivery_state = 'dropped', delivery_claim = NULL,"
                             " delivery_claimed_at = NULL, updated_at = ? WHERE delegation_id = ?"
                             " AND delivery_state = 'pending'",
                             [(when, i) for (i,) in rows])
            return [i for (i,) in rows]

        return self.db.write(change)

    def claim_all(self, origin_session: str) -> list[Completion]:
        return [c for i in self.pending(origin_session) if (c := self.claim(i)) is not None]
