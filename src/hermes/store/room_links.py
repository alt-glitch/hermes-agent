"""The home side of RoomLink: how a group chat reaches each member another computer's gateway serves (main's
gateway/hosted_room_links.py over persistence/sqlite/gateway/hosted_room_peers.py, in the hosting profile's state.db
with main's tables).

A link is the grant that member's gateway signed for its seat, the endpoint and catalog it was checked against, and the
route identity every dispatch carries. A grant the home was handed but can no longer keep (its room ended, or a newer
grant replaced it) is a revoke the home owes that gateway: kept until paid or past the grant's last horizon, so a room
never leaves a working grant behind it.
"""

import hashlib
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING

from hermes.core.units import EpochSeconds

if TYPE_CHECKING:
    from hermes.store.rooms import MemberId, RoomId

MAX_LINKS = 512
MAX_OWED_REVOKE_SECONDS = 30 * 24 * 60 * 60
MAX_OWED_REVOKES_PER_MEMBER = 4
MAX_OWED_REVOKES = 512


class LinksFull(Exception):
    """No room left to record a link or an owed revoke (main's OwedRevokesFullError / "too many stored room links")."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RoomLinkRow:
    """One member's route as main stores it in `hosted_room_links`."""

    room_id: RoomId
    member_id: MemberId
    target_url: str
    target_profile: str
    grant: str
    catalog_json: str
    transport_security: str
    cancellation_scope_id: str = ""
    """With the trace: the route's identity, kept across re-registration (`route_identity`); set when stored."""
    trace_id: str = ""
    status: str = "ready"


def grant_digest(grant: str) -> str:
    """The non-secret key an owed revoke is stored and logged under (main's `grant_digest`)."""
    return hashlib.sha256(grant.encode("utf-8")).hexdigest()


def route_identity(conn: sqlite3.Connection, *, authority: str, room_id: RoomId,
                   member_id: MemberId) -> tuple[str, str]:
    """`(cancellation_scope_id, trace_id)` of a member's route (main's `route_identity`). The member's gateway
    fingerprints every dispatch under its idempotency key, so a route registered again with a fresh grant keeps the
    pair already stored; a new one derives it from the home's authority, the room and the member."""
    stored = conn.execute("SELECT cancellation_scope_id, trace_id FROM hosted_room_links"
                          " WHERE room_id=? AND member_id=?", (room_id, member_id)).fetchone()
    if stored is not None and stored[0] and stored[1]:
        return str(stored[0]), str(stored[1])
    seed = "\0".join((authority, room_id, member_id)).encode("utf-8")
    return f"cancel-{room_id}", "trace-" + hashlib.sha256(seed).hexdigest()[:32]


def owe_revoke(conn: sqlite3.Connection, *, room_id: RoomId, member_id: MemberId, target_url: str, grant: str,
               expiry: Callable[[str], float], now: EpochSeconds, held: bool = False) -> None:
    """Record a revoke this home owes a member's gateway (main's `_owe_revoke_locked`), kept until the grant's last
    horizon (*expiry*) or 30 days. A *held* one waits for the room's end: a longer-lived grant a newer one replaced."""
    expires_at = min(expiry(grant), now + MAX_OWED_REVOKE_SECONDS)
    digest = grant_digest(grant)
    if conn.execute("SELECT 1 FROM hosted_room_owed_revokes WHERE room_id=? AND member_id=? AND grant_digest=?",
                    (room_id, member_id, digest)).fetchone() is not None:
        return
    owed = conn.execute("SELECT COUNT(*) FROM hosted_room_owed_revokes WHERE room_id=? AND member_id=?",
                        (room_id, member_id)).fetchone()[0]
    if int(owed) >= MAX_OWED_REVOKES_PER_MEMBER:
        raise LinksFull("too many owed revokes for this group chat member")
    if int(conn.execute("SELECT COUNT(*) FROM hosted_room_owed_revokes").fetchone()[0]) >= MAX_OWED_REVOKES:
        # A grant past its expiry passes nowhere: its row is the one to give up.
        conn.execute("DELETE FROM hosted_room_owed_revokes WHERE expires_at<=?", (now,))
        if int(conn.execute("SELECT COUNT(*) FROM hosted_room_owed_revokes").fetchone()[0]) >= MAX_OWED_REVOKES:
            raise LinksFull("too many owed room grant revokes")
    conn.execute("INSERT INTO hosted_room_owed_revokes(room_id, member_id, grant_digest, target_url, grant, expires_at,"
                 " next_attempt_at, created_at, held) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
                 " ON CONFLICT(room_id, member_id, grant_digest) DO NOTHING",
                 (room_id, member_id, digest, target_url, grant, expires_at, now, now, int(held)))


def save(conn: sqlite3.Connection, link: RoomLinkRow, *, now: EpochSeconds, expiry: Callable[[str], float]) -> None:
    """Store *link* as the member's route (main's `upsert_room_link_record(hold_replaced=True)`). The grant it
    replaces is owed a revoke at the room's end when it would outlive the new one (*expiry*: a grant's last
    horizon)."""
    existing = conn.execute("SELECT target_url, grant FROM hosted_room_links WHERE room_id=? AND member_id=?",
                            (link.room_id, link.member_id)).fetchone()
    if existing is None and int(conn.execute("SELECT COUNT(*) FROM hosted_room_links").fetchone()[0]) >= MAX_LINKS:
        raise LinksFull("too many stored room links")
    if existing is not None and existing[1] != link.grant and expiry(existing[1]) > expiry(link.grant):
        owe_revoke(conn, room_id=link.room_id, member_id=link.member_id, target_url=str(existing[0]),
                   grant=str(existing[1]), expiry=expiry, now=now, held=True)
    conn.execute(
        "INSERT INTO hosted_room_links(room_id, member_id, target_url, target_profile, grant, catalog_json,"
        " cancellation_scope_id, trace_id, transport_security, status, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(room_id, member_id) DO UPDATE SET"
        " target_url=excluded.target_url, target_profile=excluded.target_profile, grant=excluded.grant,"
        " catalog_json=excluded.catalog_json, cancellation_scope_id=excluded.cancellation_scope_id,"
        " trace_id=excluded.trace_id, transport_security=excluded.transport_security, status=excluded.status,"
        " updated_at=excluded.updated_at",
        (link.room_id, link.member_id, link.target_url, link.target_profile, link.grant, link.catalog_json,
         link.cancellation_scope_id, link.trace_id, link.transport_security, link.status, now))
    conn.execute("DELETE FROM hosted_room_owed_revokes WHERE room_id=? AND member_id=? AND grant_digest=? AND held=1",
                 (link.room_id, link.member_id, grant_digest(link.grant)))


def link(conn: sqlite3.Connection, room_id: RoomId, member_id: MemberId) -> RoomLinkRow | None:
    row = conn.execute("SELECT room_id, member_id, target_url, target_profile, grant, catalog_json,"
                       " transport_security, cancellation_scope_id, trace_id, status FROM hosted_room_links"
                       " WHERE room_id=? AND member_id=?", (room_id, member_id)).fetchone()
    return None if row is None else RoomLinkRow(**dict(zip((f.name for f in fields(RoomLinkRow)), row, strict=True)))


@dataclass(frozen=True, slots=True, kw_only=True)
class RemoteRun:
    """The run a member's gateway admitted for one attempt (main's `hosted_room_remote_runs` receipt): written once the
    admission answered, so a home that restarts finds the run instead of admitting the attempt again."""

    room_id: RoomId
    home_install_id: str
    authority_gateway_id: str
    authority_epoch: int
    member_id: MemberId
    target_install_id: str
    target_profile: str
    task_id: str
    execution_generation: int
    run_id: str = ""
    session_id: str = ""


_RUN_IDENTITY = ("room_id", "home_install_id", "authority_gateway_id", "authority_epoch", "member_id",
                 "target_install_id", "target_profile", "task_id", "execution_generation")
_RUN_WHERE = " AND ".join(f"{name}=?" for name in _RUN_IDENTITY)


def remote_run(conn: sqlite3.Connection, attempt: RemoteRun) -> RemoteRun | None:
    row = conn.execute(f"SELECT run_id, session_id FROM hosted_room_remote_runs WHERE {_RUN_WHERE}",
                       tuple(getattr(attempt, name) for name in _RUN_IDENTITY)).fetchone()
    return None if row is None else RemoteRun(**{name: getattr(attempt, name) for name in _RUN_IDENTITY},
                                              run_id=str(row[0]), session_id=str(row[1]))


def save_remote_run(conn: sqlite3.Connection, run: RemoteRun, now: EpochSeconds) -> None:
    """Keep the receipt; one already kept for the attempt must name the same run (main refuses a conflict)."""
    existing = remote_run(conn, run)
    if existing is not None:
        if (existing.run_id, existing.session_id) != (run.run_id, run.session_id):
            raise ValueError("remote run receipt conflicts with its logical task")
        conn.execute(f"UPDATE hosted_room_remote_runs SET updated_at=? WHERE {_RUN_WHERE}",
                     (now, *(getattr(run, name) for name in _RUN_IDENTITY)))
        return
    conn.execute("INSERT INTO hosted_room_remote_runs(room_id, home_install_id, authority_gateway_id, authority_epoch,"
                 " member_id, target_install_id, target_profile, task_id, execution_generation, run_id, session_id,"
                 " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (*(getattr(run, name) for name in _RUN_IDENTITY), run.run_id, run.session_id, now, now))


def drop_remote_run(conn: sqlite3.Connection, run: RemoteRun) -> bool:
    """Forget an attempt's receipt while it still names *run*'s run: its member gateway answered it holds no such run
    (main's `drop_remote_run_receipt`)."""
    return conn.execute(f"DELETE FROM hosted_room_remote_runs WHERE {_RUN_WHERE} AND run_id=?",
                        (*(getattr(run, name) for name in _RUN_IDENTITY), run.run_id)).rowcount == 1


def set_status(conn: sqlite3.Connection, room_id: RoomId, member_id: MemberId, status: str, now: EpochSeconds) -> None:
    """A route's state as the home last found it (main's statuses: ready, needs_reauthorization, unavailable)."""
    conn.execute("UPDATE hosted_room_links SET status=?, updated_at=? WHERE room_id=? AND member_id=?",
                 (status, now, room_id, member_id))


def retire(conn: sqlite3.Connection, room_id: RoomId, now: EpochSeconds, expiry: Callable[[str], float]) -> None:
    """The group ended: every route's grant becomes a revoke this home owes, and the grants it held back for the
    group's end come due (main `retire_room_link_records(owe_routes=True)`, 8eb5ea845a: Disband finishes while a
    member's gateway is unreachable; the revokes are paid later). Raises `LinksFull` with no room to owe them."""
    for target_url, member_id, grant in conn.execute(
            "SELECT target_url, member_id, grant FROM hosted_room_links WHERE room_id=?", (room_id,)).fetchall():
        owe_revoke(conn, room_id=room_id, member_id=member_id, target_url=target_url, grant=grant, expiry=expiry,
                   now=now)
    conn.execute("UPDATE hosted_room_owed_revokes SET held=0, next_attempt_at=? WHERE room_id=? AND held=1",
                 (now, room_id))
    conn.execute("DELETE FROM hosted_room_links WHERE room_id=?", (room_id,))


@dataclass(frozen=True, slots=True)
class OwedRevoke:
    room_id: RoomId
    member_id: MemberId
    grant_digest: str
    target_url: str
    grant: str
    attempts: int


def due(conn: sqlite3.Connection, now: EpochSeconds, limit: int = 16) -> tuple[OwedRevoke, ...]:
    """The revokes to try now, oldest first; one past its grant's life is given up (it passes nowhere)."""
    conn.execute("DELETE FROM hosted_room_owed_revokes WHERE expires_at<=?", (now,))
    rows = conn.execute("SELECT room_id, member_id, grant_digest, target_url, grant, attempts"
                        " FROM hosted_room_owed_revokes WHERE held=0 AND next_attempt_at<=? AND expires_at>?"
                        " ORDER BY next_attempt_at, created_at LIMIT ?", (now, now, limit)).fetchall()
    return tuple(OwedRevoke(*row) for row in rows)


def paid(conn: sqlite3.Connection, owed: OwedRevoke) -> None:
    conn.execute("DELETE FROM hosted_room_owed_revokes WHERE room_id=? AND member_id=? AND grant_digest=?",
                 (owed.room_id, owed.member_id, owed.grant_digest))


def unpaid(conn: sqlite3.Connection, owed: OwedRevoke, now: EpochSeconds) -> None:
    """Try again later: 30 s, doubling, at most an hour apart."""
    delay = min(3600.0, 30.0 * 2 ** min(owed.attempts, 7))
    conn.execute("UPDATE hosted_room_owed_revokes SET attempts=attempts+1, next_attempt_at=?"
                 " WHERE room_id=? AND member_id=? AND grant_digest=?",
                 (now + delay, owed.room_id, owed.member_id, owed.grant_digest))
