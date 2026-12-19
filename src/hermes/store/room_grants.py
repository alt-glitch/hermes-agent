"""The member side's record of RoomLink grants it minted: which room seats are reserved for which room authority, and
which grant scopes were revoked (main's persistence/sqlite/gateway/hosted_room_peers.py over the install's
`shared-state.db`, tables from _hosted_rooms_schema.py).

The rows live where main keeps them, `<root>/shared-state.db`, with main's table definitions, so a seat a room on
another gateway holds keeps working across an upgrade or a downgrade of this install. A grant is honoured only while
its seat's reservation is live, unrevoked and names the grant's room authority; revoking a scope fences every grant
issued for it up to that moment.
"""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from hermes.core.units import EpochSeconds

SHARED_STATE = "shared-state.db"
ISSUE_AFTER_FENCE = 0.001
"""Seconds past a scope's fence a grant minted behind it is dated (milliseconds survive main's float columns)."""
_DDL = (
    """CREATE TABLE IF NOT EXISTS hosted_room_revoked_grants (
            scope_key TEXT PRIMARY KEY,
            expires_at REAL NOT NULL,
            revoked_before REAL NOT NULL
        )""",
    """CREATE TABLE IF NOT EXISTS hosted_room_peer_reservations (
            room_id TEXT NOT NULL,
            member_id TEXT NOT NULL,
            target_profile TEXT NOT NULL,
            authority_gateway_id TEXT NOT NULL,
            authority_epoch INTEGER NOT NULL CHECK (authority_epoch >= 1),
            expires_at REAL NOT NULL,
            revoked_at REAL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (room_id, member_id, target_profile)
        )""",
)
_SCOPE = ("room_id", "home_install_id", "authority_gateway_id", "authority_epoch", "member_id", "target_install_id",
          "target_profile")


class Outranked(Exception):
    """A live reservation of the seat belongs to a newer room authority (main's `AuthorityConflictError`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Scope:
    """One grant's seat, as its claims name it."""

    room_id: str
    home_install_id: str
    authority_gateway_id: str
    authority_epoch: int
    member_id: str
    target_install_id: str
    target_profile: str
    issued_at: float = 0.0

    def key(self) -> str:
        """main's `room_grant_scope_key`: sha256 of the seven scope claims as text, in canonical JSON."""
        fields = {name: str(getattr(self, name) or "") for name in _SCOPE}
        if not all(fields.values()):
            raise ValueError("room grant scope is incomplete")
        return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class RoomGrants:
    """The grant records of the install at *root* (the root's `shared-state.db`, created on first write)."""

    def __init__(self, root: Path) -> None:
        self.path = root / SHARED_STATE

    def _write(self, change: Callable[[sqlite3.Connection], None]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=15, isolation_level=None)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("BEGIN IMMEDIATE")
            try:
                for ddl in _DDL:
                    conn.execute(ddl)
                change(conn)
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def _read[T](self, query: Callable[[sqlite3.Connection], T], empty: T) -> T:
        if not self.path.exists():
            return empty
        with closing(sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, timeout=15)) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"hosted_room_revoked_grants", "hosted_room_peer_reservations"} <= tables:
                return empty
            return query(conn)

    def reserve(self, scope: Scope, expires_at: EpochSeconds, now: float) -> None:
        """Reserve the seat for the grant's authority (main's `reserve_peer_room`): refused when a live reservation of
        the room and profile, or the seat's own row, belongs to a newer epoch or to another gateway at the same epoch;
        older epochs' reservations of the room are revoked."""
        if expires_at <= now:
            raise ValueError("peer room reservation must expire in the future")
        seat = (scope.room_id, scope.member_id, scope.target_profile)
        gateway, epoch = scope.authority_gateway_id, int(scope.authority_epoch)

        def outranks(row: tuple[str, int]) -> bool:
            return int(row[1]) > epoch or (int(row[1]) == epoch and str(row[0]) != gateway)

        def change(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM hosted_room_peer_reservations WHERE expires_at<=?", (now,))
            live = conn.execute(
                "SELECT authority_gateway_id, authority_epoch FROM hosted_room_peer_reservations WHERE room_id=? AND "
                "target_profile=? AND expires_at>? AND revoked_at IS NULL", (scope.room_id, scope.target_profile, now))
            if any(outranks(row) for row in live.fetchall()):
                raise Outranked("peer room reservation authority changed")
            conn.execute("UPDATE hosted_room_peer_reservations SET revoked_at=?, updated_at=? WHERE room_id=? AND "
                         "target_profile=? AND authority_epoch<? AND revoked_at IS NULL",
                         (now, now, scope.room_id, scope.target_profile, epoch))
            own = conn.execute("SELECT authority_gateway_id, authority_epoch FROM hosted_room_peer_reservations WHERE "
                               "room_id=? AND member_id=? AND target_profile=?", seat).fetchone()
            if own is not None and outranks(own):
                raise Outranked("peer room reservation authority changed")
            conn.execute(
                "INSERT INTO hosted_room_peer_reservations(room_id, member_id, target_profile, authority_gateway_id, "
                "authority_epoch, expires_at, revoked_at, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?) "
                "ON CONFLICT(room_id, member_id, target_profile) DO UPDATE SET "
                "authority_gateway_id=excluded.authority_gateway_id, authority_epoch=excluded.authority_epoch, "
                "expires_at=MAX(hosted_room_peer_reservations.expires_at, excluded.expires_at), revoked_at=NULL, "
                "updated_at=excluded.updated_at", (*seat, gateway, epoch, expires_at, now, now))

        self._write(change)

    def revoke(self, scope: Scope, expires_at: EpochSeconds, now: float) -> None:
        """Revoke every grant issued up to *now* for the scope, until *expires_at* (main's `revoke_room_grant_scope`);
        the seat's reservation under that authority goes too. Nothing is written for a horizon already past.

        The fence covers at least the grant the revoke names (*scope*'s issue time): a wall clock that stepped back
        since that grant was minted would otherwise leave it unfenced, and live again once the seat is re-invited."""
        key = scope.key()
        if expires_at <= now:
            return
        fence = max(now, float(scope.issued_at or 0))

        def change(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM hosted_room_revoked_grants WHERE expires_at<=?", (now,))
            conn.execute(
                "INSERT INTO hosted_room_revoked_grants(scope_key, expires_at, revoked_before) VALUES (?, ?, ?) "
                "ON CONFLICT(scope_key) DO UPDATE SET "
                "expires_at=MAX(hosted_room_revoked_grants.expires_at, excluded.expires_at), "
                "revoked_before=MAX(hosted_room_revoked_grants.revoked_before, excluded.revoked_before)",
                (key, expires_at, fence))
            conn.execute("UPDATE hosted_room_peer_reservations SET revoked_at=?, updated_at=? WHERE room_id=? AND "
                         "member_id=? AND target_profile=? AND authority_gateway_id=? AND authority_epoch=?",
                         (now, now, scope.room_id, scope.member_id, scope.target_profile, scope.authority_gateway_id,
                          int(scope.authority_epoch)))

        self._write(change)

    def issue_time(self, scope: Scope, now: float) -> float:
        """When a new grant for *scope* is issued: *now*, or just after the scope's fence when the wall clock stepped
        back behind it (a grant minted after a revoke is never covered by it)."""
        key = scope.key()
        row = self._read(lambda conn: conn.execute(
            "SELECT revoked_before FROM hosted_room_revoked_grants WHERE scope_key=? AND expires_at>?",
            (key, now)).fetchone(), None)
        return now if row is None or float(row[0]) < now else float(row[0]) + ISSUE_AFTER_FENCE

    def revoked(self, scope: Scope, now: float) -> bool:
        """Whether the grant was issued before its scope's live revocation fence."""
        key = scope.key()
        row = self._read(lambda conn: conn.execute(
            "SELECT revoked_before FROM hosted_room_revoked_grants WHERE scope_key=? AND expires_at>?",
            (key, now)).fetchone(), None)
        return row is not None and float(scope.issued_at or 0) <= float(row[0])

    def current(self, scope: Scope, now: float) -> bool:
        """Whether the seat's reservation is live, unrevoked and held by the grant's room authority."""
        return self._read(lambda conn: conn.execute(
            "SELECT 1 FROM hosted_room_peer_reservations WHERE room_id=? AND member_id=? AND target_profile=? AND "
            "authority_gateway_id=? AND authority_epoch=? AND expires_at>? AND revoked_at IS NULL LIMIT 1",
            (scope.room_id, scope.member_id, scope.target_profile, scope.authority_gateway_id,
             int(scope.authority_epoch), now)).fetchone(), None) is not None
