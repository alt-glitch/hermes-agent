"""The request ledger: one row per user input a session admitted, keyed by the client's request id.

`session_admissions` holds `UNIQUE(principal_id, target_session_id, request_id)` and a payload
digest, so an input is admitted once whatever the delay or the number of retries, and a request
id reused with other content is refused. Status runs `queued -> started -> terminal`; a process
that dies leaves `started` rows, which the next one marks `unknown`, and `queued` rows, which
the next one runs (`queued()` returns them in arrival order).

The agent stores a turn's user row (and, for a new session, the session with it) under the
request id as its `message_uid`; the admission is marked started right after. A process that dies
between the two leaves the row without a started admission, so `stored` is the other half of the
lookup: an input whose row exists was admitted, whatever the ledger says.
"""

import enum
import hashlib
import json
import sqlite3
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NewType

from hermes.store.db import Database

PRINCIPAL = "local"
AdmissionId = NewType("AdmissionId", str)


class Status(enum.Enum):
    QUEUED = "queued"
    STARTED = "started"
    UNKNOWN = "unknown"
    TERMINAL = "terminal"


class Intent(enum.Enum):
    QUEUE = "queue"
    STEER = "steer"
    REDIRECT = "redirect"


class Reused(Exception):
    """The request id was admitted before with different content."""


@dataclass(frozen=True, slots=True)
class Admission:
    seq: int
    id: AdmissionId
    session: str
    request: str
    intent: Intent
    status: Status
    outcome: str | None
    payload: Mapping[str, Any]


def digest(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Admissions:
    def __init__(self, db: Database) -> None:
        self.db = db

    def find(self, session: str, request: str) -> Admission | None:
        return self.db.read(lambda conn: _find(conn, session, request))

    def queue(self, session: str, request: str, intent: Intent, payload: Mapping[str, Any]) -> tuple[Admission, bool]:
        """Admit an input to wait; (the admission, whether it is new)."""
        def write(conn: sqlite3.Connection) -> tuple[Admission, bool]:
            existing = _existing(conn, session, request, payload)
            if existing is not None:
                return existing, False
            _insert(conn, session, request, intent, payload, Status.QUEUED, None, None)
            return _must(conn, session, request), True

        return self.db.write(write)

    def begin(self, session: str, request: str, intent: Intent, payload: Mapping[str, Any], *, epoch: int,
              generation: int) -> tuple[Admission, bool]:
        """Mark an input started (admitting it if it never queued). Returns (the admission, whether
        this call started it)."""
        def write(conn: sqlite3.Connection) -> tuple[Admission, bool]:
            existing = _existing(conn, session, request, payload)
            if existing is not None and existing.status is not Status.QUEUED:
                return existing, False
            if existing is None:
                _insert(conn, session, request, intent, payload, Status.STARTED, epoch, generation)
            else:
                conn.execute("UPDATE session_admissions SET status = 'started', owner_epoch = ?, generation = ?"
                             " WHERE admission_id = ?", (epoch, generation, existing.id))
            return _must(conn, session, request), True

        return self.db.write(write)

    def stored(self, session: str, request: str) -> bool:
        """Whether the session's live history holds a message stored under *request* (its user row or a
        steer). Only the crash window between storing a row and starting its admission needs this,
        and that row is the newest, so active rows suffice (`idx_messages_session_uid`)."""
        return self.db.read(lambda conn: conn.execute(
            "SELECT 1 FROM messages WHERE session_id = ? AND message_uid = ? AND active = 1 LIMIT 1",
            (session, request)).fetchone()) is not None

    def finish(self, admission_id: AdmissionId, outcome: str) -> None:
        self.db.write(lambda conn: conn.execute(
            "UPDATE session_admissions SET status = 'terminal', outcome = ? WHERE admission_id = ?",
            (outcome, admission_id)))

    def queued(self) -> list[Admission]:
        """Inputs admitted but never started, oldest first, across sessions."""
        rows = self.db.read(lambda conn: conn.execute(
            f"SELECT {_COLUMNS} FROM session_admissions WHERE principal_id = ? AND status = 'queued' ORDER BY seq",
            (PRINCIPAL,)).fetchall())
        return [_admission(row) for row in rows]

    def abandon_started(self, epoch: int) -> int:
        """Inputs another process started and never finished: their outcome is unknown."""
        return self.db.write(lambda conn: conn.execute(
            "UPDATE session_admissions SET status = 'unknown' WHERE principal_id = ? AND status = 'started'"
            " AND owner_epoch IS NOT ?", (PRINCIPAL, epoch)).rowcount)


_COLUMNS = "seq, admission_id, target_session_id, request_id, intent, status, outcome, payload_json"


def _admission(row: tuple[Any, ...]) -> Admission:
    seq, admission_id, session, request, intent, status, outcome, payload = row
    return Admission(seq=seq, id=AdmissionId(admission_id), session=session, request=request, intent=Intent(intent),
                     status=Status(status), outcome=outcome, payload=json.loads(payload))


def _find(conn: sqlite3.Connection, session: str, request: str) -> Admission | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM session_admissions WHERE principal_id = ? AND target_session_id = ?"
                       " AND request_id = ?", (PRINCIPAL, session, request)).fetchone()
    return _admission(row) if row else None


def _must(conn: sqlite3.Connection, session: str, request: str) -> Admission:
    found = _find(conn, session, request)
    assert found is not None
    return found


def _existing(conn: sqlite3.Connection, session: str, request: str, payload: Mapping[str, Any]) -> Admission | None:
    found = _find(conn, session, request)
    if found is not None and digest(found.payload) != digest(payload):
        raise Reused(request)
    return found


def _insert(conn: sqlite3.Connection, session: str, request: str, intent: Intent, payload: Mapping[str, Any],
            status: Status, epoch: int | None, generation: int | None) -> None:
    conn.execute(
        "INSERT INTO session_admissions (admission_id, request_id, principal_id, target_session_id, lineage_json,"
        " payload_json, payload_digest, intent, status, owner_epoch, generation)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (uuid.uuid4().hex, request, PRINCIPAL, session, json.dumps({"session": session}),
         json.dumps(payload, sort_keys=True, ensure_ascii=False), digest(payload), intent.value, status.value, epoch,
         generation))
