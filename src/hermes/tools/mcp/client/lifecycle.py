"""The life of one connection to one MCP server, as data: states, events and the one table of
legal moves. `Connection` (in `client.connection`) owns a `Lifecycle` and changes state only through
`Lifecycle.fire`; `formal/mcp_connection/` models the same table.

    IDLE ─start─▶ CONNECTING ─connected─▶ LIVE ─dropped─▶ DEGRADED ─retry─▶ CONNECTING
                      │  └─failed─▶ DEGRADED      │  └─recycle─▶ RECYCLED ─start─▶ CONNECTING
                      └─give_up─▶ PARKED ─wake─▶ CONNECTING
    any ─close─▶ CLOSED

Bounds the table carries with it: a connect attempt exists only in CONNECTING, so there is at most
one per connection; the retry budget (3 before the first success, 5 after) and the parked probe
interval (300 s doubling to 3600 s) live in `Lifecycle`, not in flags on the connection.
"""

import enum
import random
from dataclasses import dataclass, field
from types import MappingProxyType


class State(enum.StrEnum):
    IDLE = "idle"                  # configured, nothing started (lazy, or not asked for yet)
    CONNECTING = "connecting"      # the one connect attempt is running
    LIVE = "live"                  # a session answers calls
    DEGRADED = "degraded"          # the last attempt or the transport failed; a retry is scheduled
    PARKED = "parked"              # retries spent or the failure is permanent; probed on a timer
    RECYCLED = "recycled"          # closed on purpose (idle or lifetime limit); the next call reconnects
    CLOSED = "closed"              # removed or shut down; never leaves


class Event(enum.StrEnum):
    START = "start"
    CONNECTED = "connected"
    FAILED = "failed"              # an attempt failed and the budget allows another
    GIVE_UP = "give_up"            # an attempt failed for good (budget spent, or permanent)
    DROPPED = "dropped"            # a live transport ended
    RETRY = "retry"                # the backoff elapsed, or a caller woke a degraded connection
    WAKE = "wake"                  # the parked probe timer fired, a caller asked, or config was reloaded
    RECYCLE = "recycle"
    CLOSE = "close"


class Park(enum.StrEnum):
    TRANSIENT = "transient"
    AUTH = "auth"                  # credentials refused: no probe until the credentials change
    PERMANENT = "permanent"        # a broken command or URL: no probe until the config changes


_S, _E = State, Event
TABLE = MappingProxyType({
    (_S.IDLE, _E.START): _S.CONNECTING,
    (_S.RECYCLED, _E.START): _S.CONNECTING,
    (_S.CONNECTING, _E.CONNECTED): _S.LIVE,
    (_S.CONNECTING, _E.FAILED): _S.DEGRADED,
    (_S.CONNECTING, _E.GIVE_UP): _S.PARKED,
    (_S.LIVE, _E.DROPPED): _S.DEGRADED,
    (_S.LIVE, _E.GIVE_UP): _S.PARKED,
    (_S.LIVE, _E.RECYCLE): _S.RECYCLED,
    (_S.DEGRADED, _E.RETRY): _S.CONNECTING,
    (_S.PARKED, _E.WAKE): _S.CONNECTING,
    **{(state, _E.CLOSE): _S.CLOSED for state in _S if state is not _S.CLOSED},
})

INITIAL_RETRIES = 3
LIVE_RETRIES = 5
BACKOFF_MAX = 60.0
PROBE_FIRST = 300.0
PROBE_MAX = 3600.0
JITTER = 0.2


class IllegalMove(Exception):
    pass


@dataclass(slots=True)
class Lifecycle:
    """The state plus the counters the table's choices read. Not thread-safe: its owner locks."""

    state: State = State.IDLE
    ever_live: bool = False
    failures: int = 0              # consecutive failed attempts since the last success
    rapid_drops: int = 0           # short connections lost without an answer after discovery
    probes: int = 0                # failed attempts while parked
    park: Park | None = None
    history: list[tuple[State, Event, State]] = field(default_factory=list)

    def can(self, event: Event) -> bool:
        return (self.state, event) in TABLE

    def fire(self, event: Event) -> State:
        target = TABLE.get((self.state, event))
        if target is None:
            raise IllegalMove(f"{event.value} is not a move from {self.state.value}")
        self.history.append((self.state, event, target))
        if len(self.history) > 64:
            del self.history[:-64]
        if target is State.LIVE:
            self.ever_live, self.failures, self.probes, self.park = True, 0, 0, None
        self.state = target
        return target

    def failure(self, *, permanent: bool = False, auth: bool = False) -> Event:
        """The event a failed attempt fires: another try while the budget lasts, else park."""
        reason = Park.AUTH if auth else Park.PERMANENT if permanent else Park.TRANSIENT
        if self.park is not None:                  # a probe from parked failed: back to parked
            self.probes += 1
            self.park = reason
            return Event.GIVE_UP
        self.failures += 1
        budget = LIVE_RETRIES if self.ever_live else INITIAL_RETRIES
        if auth or permanent or self.failures > budget:
            self.park = reason
            return Event.GIVE_UP
        return Event.FAILED

    def dropped(self) -> None:
        """A handshake does not reset the rapid-drop budget. A real answer or a stable session does."""
        self.rapid_drops += 1
        if self.rapid_drops > LIVE_RETRIES:
            self.park = Park.TRANSIENT
            self.fire(Event.GIVE_UP)
        else:
            self.fire(Event.DROPPED)

    def backoff(self) -> float:
        """Seconds before the next retry from DEGRADED: 1 s doubling to 60 s, ±20 %."""
        base = min(BACKOFF_MAX, 2.0 ** max(0, self.failures - 1))
        return base * random.uniform(1 - JITTER, 1 + JITTER)

    def probe_after(self) -> float | None:
        """Seconds until the parked self-probe; None when only a change of input may revive it."""
        if self.park in (Park.AUTH, Park.PERMANENT):
            return None
        return min(PROBE_MAX, PROBE_FIRST * 2 ** self.probes)
