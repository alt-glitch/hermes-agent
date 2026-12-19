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

from hermes.core.units import EpochSeconds

MAX_LINKS = 512
MAX_OWED_REVOKE_SECONDS = 30 * 24 * 60 * 60
MAX_OWED_REVOKES_PER_MEMBER = 4
MAX_OWED_REVOKES = 512


class LinksFull(Exception):
    """No room left to record a link or an owed revoke (main's OwedRevokesFullError / "too many stored room links")."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RoomLinkRow:
    """One member's route as main stores it in `hosted_room_links`."""

    room_id: str
    member_id: str
    target_url: str
    target_profile: str
    grant: str
    catalog_json: str
    cancellation_scope_id: str
    trace_id: str
    transport_security: str
    status: str = "ready"


def grant_digest(grant: str) -> str:
    """The non-secret key an owed revoke is stored and logged under (main's `grant_digest`)."""
    return hashlib.sha256(grant.encode("utf-8")).hexdigest()


def route_identity(conn: sqlite3.Connection, *, home: str, room_id: str, member_id: str) -> tuple[str, str]:
    """`(cancellation_scope_id, trace_id)` of a member's route (main's `route_identity`). The member's gateway
    fingerprints every dispatch under its idempotency key, so a route registered again with a fresh grant keeps the
    pair already stored; a new one derives it from the home, room and member."""
    stored = conn.execute("SELECT cancellation_scope_id, trace_id FROM hosted_room_links"
                          " WHERE room_id=? AND member_id=?", (room_id, member_id)).fetchone()
    if stored is not None and stored[0] and stored[1]:
        return str(stored[0]), str(stored[1])
    seed = "\0".join((home, room_id, member_id)).encode("utf-8")
    return f"cancel-{room_id}", "trace-" + hashlib.sha256(seed).hexdigest()[:32]


def owe_revoke(conn: sqlite3.Connection, *, room_id: str, member_id: str, target_url: str, grant: str,
               expires_at: float, now: EpochSeconds, held: bool = False) -> None:
    """Record a revoke this home owes a member's gateway (main's `_owe_revoke_locked`). A *held* one waits for the
    room's end: a longer-lived grant a newer one replaced."""
    expires_at = min(float(expires_at), now + MAX_OWED_REVOKE_SECONDS)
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
                   grant=str(existing[1]), expires_at=expiry(existing[1]), now=now, held=True)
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


def link(conn: sqlite3.Connection, room_id: str, member_id: str) -> RoomLinkRow | None:
    row = conn.execute("SELECT room_id, member_id, target_url, target_profile, grant, catalog_json,"
                       " cancellation_scope_id, trace_id, transport_security, status FROM hosted_room_links"
                       " WHERE room_id=? AND member_id=?", (room_id, member_id)).fetchone()
    return None if row is None else RoomLinkRow(**dict(zip((f.name for f in fields(RoomLinkRow)), row, strict=True)))
