"""Compact settled work into main's exact-retry receipts before removing a session.

Everything here runs under the deletion transaction. A malformed receipt or an existing
identity cannot be overwritten: the whole delete rolls back, including earlier siblings.
"""

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass

from hermes.core.ids import SessionId
from hermes.core.json import JsonObject, as_str
from hermes.store import lineage

API_BINDING_PREFIX = "gateway.api.binding.v1."
RETIRED_PREFIX = "gateway.retired_session.v1."
_ADMISSION = "gateway.terminal_admission.v1."
_IDENTITY = "gateway.terminal_identity.v1."
_WORKER = "gateway.terminal_worker.v1."
_RESULT = "gateway.admission.result.v1."
_ROUTE_KEYS = (API_BINDING_PREFIX, "gateway.api.settings.v1.", "gateway.viewer_close.v1:")
_TRANSCRIPT = ("messages", "last_reasoning", "tools", "_turn_user_row")

type Cell = str | int | float | bytes | None
type Row = dict[str, Cell]


@dataclass(frozen=True, slots=True)
class RetiredAdmission:
    """What a retired session keeps of an admitted request: enough to answer an exact retry."""

    seq: int
    admission_id: str
    intent: str
    outcome: str | None
    payload_digest: str | None


class DeleteRefused(Exception):
    """The task changed, work is unfinished, or the retry ledger cannot safely be preserved."""


def retired(conn: sqlite3.Connection, session: str) -> bool:
    return conn.execute("SELECT 1 FROM state_meta WHERE key=?", (RETIRED_PREFIX + session,)).fetchone() is not None


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _fingerprint(session: str, **payload: object) -> str:
    canonical = _encode({"target": session, "payload": payload})
    return hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()


def _identity(principal: str, session: str, request: str) -> str:
    return _IDENTITY + _fingerprint(session, principal=principal, request=request)


def _object(text: Cell) -> JsonObject:
    if not isinstance(text, str | bytes):
        raise TypeError("Expected receipt text")
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("Expected a receipt object")
    return value


def previous(conn: sqlite3.Connection, principal: str, session: str, request: str) -> RetiredAdmission | None:
    """Look up a retired request without its original user content."""
    key = _identity(principal, session, request)
    saved = conn.execute("SELECT value FROM state_meta WHERE key=?", (key,)).fetchone()
    if saved is None:
        return None
    ident = json.loads(saved[0])
    if isinstance(ident, str):
        row = conn.execute("SELECT value FROM state_meta WHERE key=?", (_ADMISSION + ident,)).fetchone()
        if row:
            data = _object(row[0])
            seq, intent, outcome = data.get("seq"), data.get("intent"), data.get("outcome")
            if (data.get("admission_id") == ident and data.get("principal_id") == principal
                    and data.get("target_session_id") == session and data.get("request_id") == request
                    and data.get("status") == "terminal" and type(seq) is int
                    and isinstance(intent, str) and isinstance(outcome, str | None)):
                return RetiredAdmission(seq, ident, intent, outcome, as_str(data.get("payload_digest")))
    raise ValueError("Damaged retired admission")


def _rows(conn: sqlite3.Connection, query: str, key: str) -> Iterator[Row]:
    cursor = conn.execute(query, (key,))
    cursor.row_factory = sqlite3.Row
    for row in cursor:
        yield dict(row)


def _text(row: Row, column: str) -> str:
    """A TEXT NOT NULL column; anything else cannot be fingerprinted (as `_encode` would refuse it)."""
    value = row[column]
    if not isinstance(value, str):
        raise TypeError(f"{column} is not text")
    return value


def _compact(conn: sqlite3.Connection, ident: str) -> None:
    key = _RESULT + ident
    row = conn.execute("SELECT value FROM state_meta WHERE key=?", (key,)).fetchone()
    if not row:
        return
    receipt = _object(row[0])
    result = receipt.get("result")
    if result is not None and not isinstance(result, dict):
        raise ValueError("Malformed stored turn result")
    if result is None:
        return
    # The storage codec references the closing assistant row to avoid duplicating
    # final_response. Preserve user-defined _stored fields through the same escape.
    if "_stored" in receipt:
        envelope = receipt["_stored"]
        versioned = envelope if (isinstance(envelope, dict) and type(envelope.get("v")) is int
                                 and envelope["v"] == 1) else None
        ref = versioned.get("reply_ref") if versioned is not None else None
        messages = result.get("messages")
        reply = messages[ref] if type(ref) is int and isinstance(messages, list) and 0 <= ref < len(messages) else None
        if (versioned is not None and versioned.keys() == {"v", "reply_ref"}
                and isinstance(result.get("final_response"), str)
                and isinstance(reply, dict) and reply.get("role") == "assistant"
                and reply.get("content", 0) is None):
            del receipt["_stored"]
        elif not (versioned is not None and versioned.keys() == {"v", "raw"}):
            receipt["_stored"] = {"v": 1, "raw": envelope}
    for field in _TRANSCRIPT:
        result.pop(field, None)
    result["messages"] = []
    conn.execute("UPDATE state_meta SET value=? WHERE key=?", (_encode(receipt), key))


def _admissions(conn: sqlite3.Connection, targets: tuple[SessionId, ...], now: float) -> None:
    where = " WHERE target_session_id IN (SELECT value FROM json_each(?))"
    ids = json.dumps(targets)
    for row in _rows(conn, "SELECT * FROM session_admissions" + where, ids):
        if row["status"] != "terminal":
            raise DeleteRefused("A session has unfinished requests.")
        _object(row["payload_json"])
        ident = _text(row, "admission_id")
        key = _identity(_text(row, "principal_id"), _text(row, "target_session_id"), _text(row, "request_id"))
        _compact(conn, ident)
        row.update(payload_json="{}", lineage_json="[]", retired_at=now)
        conn.execute("INSERT INTO state_meta(key,value) VALUES (?,?),(?,?)",
                     (_ADMISSION + ident, _encode(row), key, _encode(ident)))
    conn.execute("DELETE FROM session_admissions" + where, (ids,))


def _workers(conn: sqlite3.Connection, targets: tuple[SessionId, ...], now: float) -> None:
    where = " WHERE session_id IN (SELECT value FROM json_each(?))"
    ids = json.dumps(targets)
    for worker in _rows(conn, "SELECT * FROM worker_executions" + where, ids):
        if worker["status"] != "terminal":
            raise DeleteRefused("A session has unfinished workers.")
        execution = _text(worker, "execution_id")
        completed = _fingerprint(_text(worker, "session_id"), operation="execution.finish", payload={})
        receipts = list(_rows(conn, "SELECT sequence,payload_digest,result_json FROM worker_receipts"
                             " WHERE execution_id=? ORDER BY sequence", execution))
        for receipt in receipts:
            # A failed worker can end on a context read. Only an explicit finish is replayable.
            if receipt["payload_digest"] != completed:
                receipt["result_json"] = None
        retired_worker = {**worker, "receipts": receipts, "retired_at": now}
        conn.execute("INSERT INTO state_meta(key,value) VALUES (?,?)", (_WORKER + execution, _encode(retired_worker)))
        conn.execute("DELETE FROM worker_receipts WHERE execution_id=?", (execution,))
    conn.execute("DELETE FROM worker_executions" + where, (ids,))


def _mutations(conn: sqlite3.Connection, targets: tuple[SessionId, ...]) -> None:
    fields = ("session_id", "target_message.session_id", "target_session_id", "previous_target_session_id")
    match = " OR ".join(f"json_extract(value,'$.result.{path}') IN (SELECT value FROM json_each(?1))"
                        for path in fields)
    rows = conn.execute(
        "SELECT key,value FROM state_meta WHERE key GLOB 'gateway.mutation.v1.*'"
        f" AND CASE WHEN json_valid(value) THEN ({match}) END", (json.dumps(targets),)).fetchall()
    for key, text in rows:
        receipt = _object(text)
        result = receipt["result"]
        if not isinstance(result, dict):  # unreachable: the query matched a field inside it
            raise TypeError("Malformed mutation receipt")
        fields_to_clear = result.keys() & {"target_message", "summary", "title"}
        if fields_to_clear:
            result.update(dict.fromkeys(fields_to_clear))
            conn.execute("UPDATE state_meta SET value=? WHERE key=?", (_encode(receipt), key))


def _retire(conn: sqlite3.Connection, targets: tuple[SessionId, ...], now: float) -> None:
    ids = json.dumps(targets)
    try:
        _admissions(conn, targets, now)
        _workers(conn, targets, now)
        _mutations(conn, targets)
    except (sqlite3.IntegrityError, TypeError, ValueError, RecursionError) as error:
        raise DeleteRefused("Cannot safely retire a malformed or conflicting request receipt.") from error
    conn.execute("""DELETE FROM gateway_routing WHERE CASE WHEN json_valid(entry_json)
        THEN json_extract(entry_json,'$.session_id') END IN (SELECT value FROM json_each(?))""", (ids,))
    conn.execute("""DELETE FROM state_meta WHERE key GLOB 'gateway.local_policy.v1:*'
        AND CASE WHEN json_valid(value) THEN json_extract(value,'$.entry.session_id') END
        IN (SELECT value FROM json_each(?))""", (ids,))
    conn.execute("""DELETE FROM state_meta WHERE key GLOB 'gateway.api.conversation.v1.*'
        AND value IN (SELECT value FROM json_each(?))""", (ids,))
    conn.executemany("DELETE FROM state_meta WHERE key=?",
                     ((prefix + sid,) for prefix in _ROUTE_KEYS for sid in targets))


def local_families(conn: sqlite3.Connection) -> Iterator[tuple[set[SessionId], bool]]:
    """The creation id, resets and current target kept by each local creation receipt."""
    rows = conn.execute("""
        SELECT value FROM state_meta WHERE key GLOB 'gateway.local_policy.v1:*' AND json_valid(value)""")
    for (raw,) in rows:
        data = json.loads(raw)
        if not isinstance(data, dict):
            continue
        entry, past = data.get("entry"), data.get("lineage")
        members = [data.get("session_id"), entry.get("session_id") if isinstance(entry, dict) else None]
        if isinstance(past, list):
            members.extend(past)
        derived = str(data.get("request_id", "")).startswith(("bot-chat:", "a2a:"))
        yield {SessionId(sid) for sid in members if isinstance(sid, str)}, derived


def _mark(conn: sqlite3.Connection, targets: tuple[SessionId, ...], now: float, sweep: bool) -> None:
    """Only a housekeeping marker for a non-derived id can expire. Never shorten a permanent fence."""
    if sweep:
        persistent = {sid for family, derived in local_families(conn) if derived for sid in family}
        persistent.update(SessionId(row[0]) for row in conn.execute(
            "SELECT id FROM sessions WHERE id IN (SELECT value FROM json_each(?))"
            " AND (source='bot_room' OR (source='api_server' AND id GLOB ?))",
            (json.dumps(targets), "api-" + "[0-9a-f]" * 16)))
        marker = _encode({"retired_at": now, "own": True, "expires": True})
        conn.executemany(
            "INSERT INTO state_meta(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            " WHERE CASE WHEN json_valid(state_meta.value) THEN json_extract(state_meta.value,'$.expires') END",
            ((RETIRED_PREFIX + sid, marker) for sid in targets if sid not in persistent))
        targets = tuple(sid for sid in targets if sid in persistent)
    tomb = json.dumps({"retired_at": now, "own": True})
    conn.executemany(
        "INSERT INTO state_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = CASE"
        " WHEN NOT json_valid(state_meta.value) THEN json_remove(excluded.value, '$.own')"
        " WHEN json_extract(state_meta.value, '$.own') IS NOT NULL OR json_extract(state_meta.value, '$.expires')"
        " THEN excluded.value ELSE json_remove(excluded.value, '$.own') END",
        ((RETIRED_PREFIX + sid, tomb) for sid in targets))


def delete(conn: sqlite3.Connection, targets: tuple[SessionId, ...], now: float, *, sweep: bool = False) -> None:
    """Fence late writers and detach surviving children in the deletion transaction."""
    for target in targets:
        _check(conn, target, now)
    _mark(conn, targets, now, sweep)
    _retire(conn, targets, now)
    ids = (json.dumps(targets),)
    conn.execute("DELETE FROM session_turn_leases WHERE conversation_id IN (SELECT value FROM json_each(?))", ids)
    # A session's held inputs (`admissions.HOLD_PREFIX`, written by `Admissions.hold`) go with it.
    conn.execute("DELETE FROM state_meta WHERE key IN (SELECT 'rpc.queue_hold.v1:' || value FROM json_each(?))", ids)
    conn.execute("DELETE FROM compression_locks WHERE session_id IN (SELECT value FROM json_each(?))", ids)
    conn.execute("UPDATE sessions SET parent_session_id = NULL WHERE parent_session_id IN"
                 " (SELECT value FROM json_each(?))", ids)
    conn.execute("DELETE FROM messages WHERE session_id IN (SELECT value FROM json_each(?))", ids)
    conn.execute("DELETE FROM sessions WHERE id IN (SELECT value FROM json_each(?))", ids)
    conn.execute("DELETE FROM system_prompts WHERE NOT EXISTS (SELECT 1 FROM sessions s WHERE"
                 " s.system_prompt_hash = system_prompts.hash OR s.tool_names = system_prompts.hash)")


def _check(conn: sqlite3.Connection, session_id: SessionId, now: float) -> None:
    """Respect a live writer on any descendant, and refuse unsettled gateway state."""
    root = lineage.root_of(conn, session_id)
    if conn.execute("SELECT 1 FROM session_turn_leases WHERE conversation_id IN (?1, ?2) AND expires_at > ?3"
                    " UNION ALL SELECT 1 FROM compression_locks WHERE session_id = ?1 AND expires_at > ?3",
                    (session_id, root, now)).fetchone():
        raise DeleteRefused(f"Cannot delete active session: session '{session_id}' (or a delegate child) "
                            "has an active turn lease or compression lock")
    if conn.execute("SELECT 1 FROM session_admissions WHERE target_session_id=?1 AND status!='terminal'"
                    " UNION ALL SELECT 1 FROM worker_executions WHERE session_id=?1 AND status!='terminal' LIMIT 1",
                    (session_id,)).fetchone():
        raise DeleteRefused(f"Cannot delete active session: session '{session_id}' has unfinished requests or workers.")
