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

A person's Stop can hold a session's queued inputs (`hold`, `held`, `release`): they stay `queued` and nothing starts
them, in this process or the next, until new input or a resume lifts the hold.
"""

import enum
import hashlib
import json
import sqlite3
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NewType

from hermes.core.ids import SessionId
from hermes.core.json import JsonMapping, NotJson, parse_object
from hermes.store import retirement
from hermes.store.db import Database

if TYPE_CHECKING:
    from hermes.store.records import MessageRecord

PRINCIPAL = "local"
CRON_OWNER = "cron-owner"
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
    skill_revision: str | None = None

    @property
    def retry_of(self) -> str | None:
        """The request this one retries (a turn lost with its process, run again on a person's Retry): the
        `retry_of` key of its payload, so `main`'s table keeps its columns."""
        value = self.payload.get("retry_of")
        return value if isinstance(value, str) and value else None


def digest(payload: JsonMapping) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def record_run(conn: sqlite3.Connection, session: str, job: str, execution: str) -> None:
    """Record the scheduler admission with its first message. The execution ledger owns liveness."""
    _insert(conn, session, f"cron:{job}:{execution}", Intent.QUEUE, {"job_id": job, "execution_id": execution},
            Status.STARTED, 0, 0, principal=CRON_OWNER)


def finish_run(conn: sqlite3.Connection, session: str) -> None:
    conn.execute("UPDATE session_admissions SET status='terminal' WHERE target_session_id=?"
                 " AND principal_id=? AND status='started'", (session, CRON_OWNER))


def run_session(db: Database, job: str, execution: str) -> str | None:
    """Look up the exact run after a restart, even if the job has fired again."""
    row = db.read(lambda conn: conn.execute(
        "SELECT target_session_id FROM session_admissions WHERE principal_id = ? AND request_id = ?",
        (CRON_OWNER, f"cron:{job}:{execution}")).fetchone())
    return row[0] if row else None


@dataclass(frozen=True, slots=True)
class RunSession:
    """A scheduler run's session, admitted under its execution id."""

    id: str
    execution: str
    started: float
    ended: float | None
    title: str | None


@dataclass(frozen=True, slots=True)
class LegacyRunSession:
    """A run an older Hermes recorded by session id alone (`cron_<job>_<stamp>`): no execution id."""

    id: str
    started: float
    ended: float | None
    title: str | None


def _after_prefix(text: str) -> str:
    """First key after all ids starting with a colon- or underscore-terminated prefix."""
    return text[:-1] + chr(ord(text[-1]) + 1)


def recent_runs(db: Database, job: str, limit: int) -> list[RunSession | LegacyRunSession]:
    """Read the two indexed id ranges of a job's runs on old and new homes."""
    prefix = f"cron:{job}:"
    legacy = f"cron_{job}_"
    timestamp = "[0-9]" * 8 + "_" + "[0-9]" * 6
    rows = db.read(lambda conn: conn.execute(
        "SELECT s.id, a.request_id, s.started_at, s.ended_at, s.title FROM session_admissions a"
        " JOIN sessions s ON s.id = a.target_session_id WHERE a.principal_id = ?"
        " AND a.request_id >= ? AND a.request_id < ? AND instr(substr(a.request_id, ?), ':') = 0"
        " UNION ALL SELECT id, NULL, started_at, ended_at, title FROM sessions"
        " WHERE source = 'cron' AND id >= ? AND id < ? AND substr(id, ?) GLOB ?"
        " ORDER BY started_at DESC LIMIT ?",
        (CRON_OWNER, prefix, _after_prefix(prefix), len(prefix) + 1, legacy, _after_prefix(legacy),
         len(legacy) + 1, timestamp, limit)).fetchall())
    return [RunSession(key, request[len(prefix):], started, ended, title) if request
            else LegacyRunSession(key, started, ended, title)
            for key, request, started, ended, title in rows]


class Admissions:
    def __init__(self, db: Database) -> None:
        self.db = db

    def find(self, session: str, request: str) -> Admission | None:
        return self.db.read(lambda conn: _find(conn, session, request))

    def retry(self, session: str, request: str, payload: JsonMapping) -> Admission | None:
        """Check both live admissions and exact retries whose session was deleted."""
        return self.db.read(lambda conn: _existing(conn, session, request, payload))

    def queue(self, session: str, request: str, intent: Intent, payload: JsonMapping, *,
              skill_revision: str | None = None) -> tuple[Admission, bool]:
        """Admit an input to wait; (the admission, whether it is new)."""
        def write(conn: sqlite3.Connection) -> tuple[Admission, bool]:
            existing = _existing(conn, session, request, payload)
            if existing is not None:
                return existing, False
            _insert(conn, session, request, intent, payload, Status.QUEUED, None, None, skill_revision=skill_revision)
            return _must(conn, session, request), True

        return self.db.write(write)

    def begin(self, session: str, request: str, intent: Intent, payload: JsonMapping, *, epoch: int,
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

    def complete_note(self, admission: Admission, message: MessageRecord) -> int | None:
        """Commit a queued local completion and its transcript row together, once.

        Resolve the tip here because the turn ahead of the note may have compressed.
        A stopped process leaves either a recoverable queued input or a completed note.
        """
        from hermes.store import lineage
        from hermes.store.sessions import insert_message

        def write(conn: sqlite3.Connection) -> int | None:
            if not conn.execute("UPDATE session_admissions SET status = 'terminal', outcome = 'noted'"
                                " WHERE admission_id = ? AND status = 'queued'", (admission.id,)).rowcount:
                return None
            members = lineage.members(conn, SessionId(admission.session))
            if not members:
                raise LookupError("the creating conversation is gone")
            return insert_message(conn, members[-1], message, None)

        return self.db.write(write)

    def queued(self) -> list[Admission]:
        """Inputs admitted but never started, oldest first, across sessions."""
        rows = self.db.read(lambda conn: conn.execute(
            f"SELECT {_COLUMNS} FROM session_admissions WHERE principal_id = ? AND status = 'queued' ORDER BY seq",
            (PRINCIPAL,)).fetchall())
        return [_admission(row) for row in rows]

    def unknown(self, session: str) -> list[Admission]:
        """The session's inputs whose outcome is unknown (their process died mid-turn), oldest first."""
        rows = self.db.read(lambda conn: conn.execute(
            f"SELECT {_COLUMNS} FROM session_admissions WHERE principal_id = ? AND target_session_id = ? AND "
            "status = 'unknown' ORDER BY seq", (PRINCIPAL, session)).fetchall())
        return [_admission(row) for row in rows]

    def hold(self, session: str) -> bool:
        """Hold the session's queued inputs: a person's Stop. They stay queued, and `held` names the session to
        every later process until `release`. False (nothing written) when nothing is queued: an empty hold would
        only gate input that arrives later."""
        def write(conn: sqlite3.Connection) -> bool:
            (last,) = conn.execute("SELECT MAX(seq) FROM session_admissions WHERE principal_id = ?"
                                   " AND target_session_id = ? AND status = 'queued'", (PRINCIPAL, session)).fetchone()
            if last is None:
                return False
            # The hold names what was queued at the Stop (up to this seq), never input admitted after it.
            conn.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, ?)", (_HOLD + session, str(last)))
            return True

        return self.db.write(write)

    def release(self, session: str) -> bool:
        """Lift the session's hold (new input, a resume). False when it held nothing."""
        return self.db.write(lambda conn: conn.execute(
            "DELETE FROM state_meta WHERE key = ?", (_HOLD + session,)).rowcount == 1)

    def held(self) -> frozenset[str]:
        """The sessions whose queued inputs a person's Stop holds: a restart must not start them (`queued` still
        returns their rows, so new input can run them first, in order). A hold whose rows all left the queue
        (finished, discarded) holds nothing, and input queued after the Stop never revives it."""
        rows = self.db.read(lambda conn: conn.execute(
            "SELECT substr(m.key, ?) FROM state_meta m WHERE m.key GLOB ? AND EXISTS (SELECT 1 FROM session_admissions"
            " a WHERE a.principal_id = ? AND a.target_session_id = substr(m.key, ?) AND a.status = 'queued'"
            " AND a.seq <= CAST(m.value AS INTEGER))",
            (len(_HOLD) + 1, _HOLD + "*", PRINCIPAL, len(_HOLD) + 1)).fetchall())
        return frozenset(session for (session,) in rows)

    def abandon_started(self, epoch: int) -> int:
        """Inputs another process started and never finished: their outcome is unknown."""
        return self.db.write(lambda conn: conn.execute(
            "UPDATE session_admissions SET status = 'unknown' WHERE principal_id = ? AND status = 'started'"
            " AND owner_epoch IS NOT ?", (PRINCIPAL, epoch)).rowcount)


_COLUMNS = "seq, admission_id, target_session_id, request_id, intent, status, outcome, payload_json, lineage_json"
# A held queue, one `state_meta` row per session (`main`'s table; `main` reads none of this build's keys). `main`
# keeps the hold in memory, so its restart lets the queue run (gateway/session_queue_hold.py); here a Stop outlives
# the process that took it (harness invariant 33). The value is the newest queued `seq` the Stop held.
_HOLD = "hermes.queue_hold.v1:"



def _admission(row: tuple[Any, ...]) -> Admission:
    seq, admission_id, session, request, intent, status, outcome, payload, lineage = row
    data = json.loads(payload)
    revision = None
    if data.get("skill") is True:
        try:
            origin = parse_object(lineage)
            value = origin.get("skill_revision")
            if origin.get("session") == session and isinstance(value, str):
                revision = value
        except NotJson:
            pass  # A legacy or unreadable origin cannot authorize a skill on restart.
    return Admission(seq=seq, id=AdmissionId(admission_id), session=session, request=request, intent=Intent(intent),
                     status=Status(status), outcome=outcome, payload=data, skill_revision=revision)


def _find(conn: sqlite3.Connection, session: str, request: str) -> Admission | None:
    row = conn.execute(f"SELECT {_COLUMNS} FROM session_admissions WHERE principal_id = ? AND target_session_id = ?"
                       " AND request_id = ?", (PRINCIPAL, session, request)).fetchone()
    return _admission(row) if row else None


def _must(conn: sqlite3.Connection, session: str, request: str) -> Admission:
    found = _find(conn, session, request)
    assert found is not None
    return found


def _existing(conn: sqlite3.Connection, session: str, request: str, payload: JsonMapping) -> Admission | None:
    found = _find(conn, session, request)
    if found is not None:
        if digest(found.payload) != digest(payload):
            raise Reused(request)
        return found
    if not retirement.retired(conn, session):
        return None
    try:
        old = retirement.previous(conn, PRINCIPAL, session, request)
        if old is None:
            raise KeyError(session)
        if old.payload_digest != digest(payload):
            raise Reused(request)
        return Admission(seq=old.seq, id=AdmissionId(old.admission_id), session=session, request=request,
                         intent=Intent(old.intent), status=Status.TERMINAL, outcome=old.outcome, payload={})
    except (TypeError, ValueError, RecursionError) as error:
        raise Reused(request) from error


def _insert(conn: sqlite3.Connection, session: str, request: str, intent: Intent, payload: JsonMapping,
            status: Status, epoch: int | None, generation: int | None, *, principal: str = PRINCIPAL,
            skill_revision: str | None = None) -> None:
    # The server's snapshot is separate from the client's idempotency key. A resend after an
    # edit must still find the same receipt, even after a session retirement scrubs this row.
    lineage = {"session": session}
    if skill_revision is not None:
        lineage["skill_revision"] = skill_revision
    conn.execute(
        "INSERT INTO session_admissions (admission_id, request_id, principal_id, target_session_id, lineage_json,"
        " payload_json, payload_digest, intent, status, owner_epoch, generation)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (uuid.uuid4().hex, request, principal, session, json.dumps(lineage),
         json.dumps(payload, sort_keys=True, ensure_ascii=False), digest(payload), intent.value, status.value, epoch,
         generation))
