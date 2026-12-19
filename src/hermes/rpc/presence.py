"""Whether a person is at a client: each connection's last input, and the clients connected (`main`'s
gateway/session_presence.py, connection level).

A notification plugin asks, as a turn ends, whether someone is at a computer that shows Hermes, so a phone can stay
quiet (the mobile connector's `desktop_active`). Each connection keeps the newest of two statements: input the
server itself saw on it (a person's message, answer, Stop, resume or take-back: `INPUT_METHODS`) and the client's
own `client.activity` report of how long ago the person last touched the device or the Hermes window. Idle time is
`now - last input`: no timer ages a record out. A report is the connection's whole statement and replaces the last
one outright (`main` 456141668f); input the server saw never moves its own clock back. A report naming sessions,
or an empty one saying it can alert, records; any other empty report, or `away` (screen locked, machine
suspending), clears the connection's presence, input seen included.

`main` also keeps per-session records for a fallback reader (`session_viewers()`); the connector reads the
connection-level list first and always gets one here, so they are not kept. Nothing is persisted: a restarted
server knows nobody. No permission, prompt or toolset reads any of it.
"""

import threading
import time
import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from hermes_plugin.hooks import Client

from hermes.core.units import Seconds

if TYPE_CHECKING:
    from hermes.rpc.server import Connection

# The requests that are the person's own hand on a connection (`main`'s INPUT_METHODS: prompt.submit and the queue
# edits, approval/clarify answers, interrupt, steer, redirect; `turn.send` carries steer and redirect here).
INPUT_METHODS = frozenset({"turn.send", "turn.respond", "turn.interrupt", "turn.resume", "turn.unqueue"})
# What one report may name (`main` 09136943b6: a report naming 16 ids of 1 MiB each stayed in memory for good).
MAX_REPORTED = 16
MAX_SESSION_ID = 256


def by_hand(method: str, params: object) -> bool:
    """Whether a request is the person's own hand: one of `INPUT_METHODS`, except a `turn.send` that says it is a
    notice (a routine's result or another agent's message a program relays: `main` touched presence only for a
    person's prompt)."""
    if method not in INPUT_METHODS:
        return False
    return not (method == "turn.send" and isinstance(params, dict) and params.get("notice") is True)


# The kinds of client `main` knows (gateway/session_client.py CLIENT_KINDS), by the name a client gives `hello`.
_KINDS = {"desktop": "desktop", "web": "webapp", "webapp": "webapp", "tui": "tui"}

type Basis = Literal["input", "system", "page"]


def kind_of(client: str) -> str:
    """The kind `main` would name a client that said *client* in `hello`; "" for one it does not know."""
    return _KINDS.get(client, "")


@dataclass(frozen=True, slots=True)
class _Record:
    at: float                     # the clock's time of the person's last input
    basis: Basis                  # "input": seen here; "system" / "page": the client's report
    can_alert: bool | None = None  # None for input seen here; a report always carries one


@dataclass(eq=False)
class Presence:
    """One connection's statements. Written from the connection's requests and read from turn threads, so every
    access holds the lock."""

    clock: Callable[[], float] = time.monotonic
    _seen: _Record | None = None
    _report: _Record | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def input(self) -> None:
        """The person's own request on this connection, now."""
        at = self.clock()
        with self._lock:
            if self._seen is None or at >= self._seen.at:
                self._seen = _Record(at, "input")

    def reported(self, sessions: int, idle: Seconds, basis: Basis, can_alert: bool | None) -> None:
        """A `client.activity` report naming *sessions* sessions, the person idle for *idle*: it replaces the last
        report. An empty one records only when it says outright that the client can alert (a client active on a view
        with no chat); otherwise it withdraws, and input seen here goes with it."""
        record = _Record(self.clock() - idle, basis, True if can_alert is None else can_alert)
        with self._lock:
            if sessions or can_alert is True:
                self._report = record
            else:
                self._report = self._seen = None

    def away(self) -> None:
        """The screen locked or the machine is suspending: nobody is at this client."""
        with self._lock:
            self._report = self._seen = None

    def read(self, kind: str) -> Client:
        """This connection as a plugin sees it: the newer of input seen here and the last report, with the report's
        `can_alert` (None while no report counts)."""
        now = self.clock()
        with self._lock:
            seen, report = self._seen, self._report
        newest = seen if report is None or (seen is not None and seen.at > report.at) else report
        return Client(kind, None if newest is None else max(0.0, now - newest.at),
                      None if report is None else report.can_alert)


class Clients:
    """The client connections of one server process, as plugins see them. A connection joins when its `hello` is
    accepted and drops out once it is closed (or collected); nothing here keeps one alive."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._live: weakref.WeakSet[Connection] = weakref.WeakSet()

    def joined(self, connection: Connection) -> None:
        with self._lock:
            self._live.add(connection)

    def present(self) -> tuple[Client, ...]:
        """Every open connection's presence, now (`main`'s `active_clients()`)."""
        with self._lock:
            live = tuple(self._live)
        return tuple(c.presence.read(kind_of(c.client)) for c in live if c.ready and not c.closed)
