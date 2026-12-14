"""A Bot Mode agent's open requests to its teammates (`message_agent`), in the sender profile's `state.db`.

One receipt per delivery, written before the teammate's Bot Chat admits the message and removed when the sender has
been woken with the outcome (main's live delivery receipt plus its waiting runner, `bots/live_delivery.py` and
`bots/dm_delivery._wait_live_dm`). A gateway that stops between the two finds the receipt at its next start and
finishes the wait, so a reply is neither lost nor delivered twice: the wake is admitted under an id derived from the
delivery's, and the receipt is removed only after it.

A delivery that ends failed, cancelled or with an unknown outcome leaves a failure record for a day: the sender's
"Waiting on teammates" strip lists it (main's `bots/delivery_status.FAILED_VISIBLE_SECONDS`, the failed receipt kept
in the teammate's folder). One that never reached the teammate is not kept (main settles it as not sent).
"""

import json
import sqlite3
from dataclasses import asdict, dataclass

from hermes.core.ids import SessionId
from hermes.store.db import Database

PREFIX = "hermes.bots.delivery.v1:"
FAILED = "hermes.bots.failed.v1:"
FAILED_VISIBLE = 24 * 3600


@dataclass(frozen=True, slots=True)
class Delivery:
    id: str
    """The request id the message was admitted under in the teammate's Bot Chat (`bot:<sha256>`)."""
    target: str
    """The teammate's profile."""
    label: str
    """How acks and the wake name it: `@scribe`."""
    sender_session: SessionId
    """The sender's Bot Chat, which the outcome wakes."""
    reply: bool
    """False: notify only; nothing waits and nothing wakes the sender."""
    created_at: float
    target_session: SessionId | None = None
    """The teammate's Bot Chat the message went into; empty until admitted."""
    call: str = ""
    """The `message_agent` call: its teammates' answers wake the sender once, together."""
    index: int = 0
    """Its place among the call's targets: the wake lists them in the order they were named."""
    epoch: str = ""
    """The server run that wrote it: a receipt without its teammate's session is still being admitted when the
    run is this one, and was cut off mid-admission when it is an earlier one."""
    preview: str = ""
    """The message without its signature, as the strip shows it."""


@dataclass(frozen=True, slots=True)
class Failure:
    """How a delivery ended when it did not end with an answer (main's failed / cancelled / ambiguous receipt)."""

    delivery: Delivery
    status: str
    """`failed`, `cancelled` or `ambiguous` (whether the teammate got it is unknown)."""
    at: float
    reason: str = ""
    error: str = ""


def record(db: Database, delivery: Delivery) -> None:
    db.write(lambda conn: conn.execute(
        "INSERT INTO state_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (PREFIX + delivery.id, json.dumps(asdict(delivery), separators=(",", ":")))))


def _values(conn: sqlite3.Connection, prefix: str) -> list[str]:
    return [value for (value,) in conn.execute("SELECT value FROM state_meta WHERE key >= ? AND key < ? ORDER BY key",
                                               (prefix, prefix + "￿"))]


def pending(db: Database) -> tuple[Delivery, ...]:
    def read(conn: sqlite3.Connection) -> tuple[Delivery, ...]:
        found = []
        for value in _values(conn, PREFIX):
            try:
                found.append(Delivery(**json.loads(value)))
            except (TypeError, ValueError):
                continue   # a damaged receipt cannot be waited on; it stays for inspection
        return tuple(found)
    return db.read(read)


def fail(db: Database, failure: Failure) -> None:
    """Keep *failure* for the strip and drop failures older than a day."""
    def write(conn: sqlite3.Connection) -> None:
        value = json.dumps(asdict(failure), separators=(",", ":"))
        conn.execute("INSERT INTO state_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = "
                     "excluded.value", (FAILED + failure.delivery.id, value))
        for gone in _failures(conn, failure.at - FAILED_VISIBLE, stale=True):
            conn.execute("DELETE FROM state_meta WHERE key = ?", (FAILED + gone.delivery.id,))
    db.write(write)


def failures(db: Database, now: float) -> tuple[Failure, ...]:
    """The failures of the last day, oldest first."""
    return db.read(lambda conn: tuple(_failures(conn, now - FAILED_VISIBLE, stale=False)))


def _failures(conn: sqlite3.Connection, cutoff: float, *, stale: bool) -> list[Failure]:
    found = []
    for value in _values(conn, FAILED):
        try:
            raw = json.loads(value)
            failure = Failure(**raw | {"delivery": Delivery(**raw["delivery"])})
        except (KeyError, TypeError, ValueError):
            continue
        if (failure.at < cutoff) == stale:
            found.append(failure)
    return sorted(found, key=lambda f: f.at)


def done(db: Database, delivery: str) -> None:
    db.write(lambda conn: conn.execute("DELETE FROM state_meta WHERE key = ?", (PREFIX + delivery,)))
