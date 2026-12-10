"""The connection lifecycle of one MCP server, as an explicit state machine.

One ``Lifecycle`` lives on each ``MCPServerTask`` (one task per profile and server). Only that task's
run loop feeds it events, on the MCP loop thread, so every decision about retrying, parking and
reviving is made here, from one table. The task performs the effects: it opens a transport while the
state is CONNECTING, waits for ``deadline`` or an accepted wake while BACKOFF, PARKED or RECYCLED, and
drops the session and its tools whenever the state leaves LIVE.

Bounds this table guarantees (``tests/property/test_tools_mcp.py`` checks them): a server usable
again is LIVE within ``PROBE_INTERVAL_MAX`` plus one backoff of clock time, unless its config marks it
``single_instance`` (another process holds it: only an explicit refresh revives it); a permanent
failure is not retried before ``PROBE_INTERVAL`` without a wake, bar one reconnect for an auth error
on a healthy session; rejected header credentials are not retried until they change or a person
asks.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Optional

INITIAL_BUDGET = 3        # failed attempts before the first connect parks
RECONNECT_BUDGET = 5      # consecutive drops or failures without a proven session before it parks
BACKOFF_MAX = 60.0        # seconds; backoff doubles from 1 s on every timed retry
GRACE_DELAY = 1.0         # one reconnect for an auth error on a session that had proven healthy
PROBE_INTERVAL = 300.0    # first self-probe of a parked server
PROBE_INTERVAL_MAX = 3600.0
JITTER = 0.2


class State(Enum):
    CONNECTING = "connecting"
    LIVE = "live"
    BACKOFF = "backoff"
    PARKED = "parked"
    RECYCLED = "recycled"
    CLOSED = "closed"


class Failure(Enum):
    """How an attempt or a live session failed (``errors.classify_failure`` maps an exception here)."""

    TRANSIENT = "transient"      # network, EOF, dead child, timeout: retry with backoff
    OAUTH = "oauth"              # an ``auth: oauth`` server rejected its token or has none usable
    AUTH = "auth"                # a 401 on any other server (an app's published token, a sign-in challenge)
    CREDENTIALS = "credentials"  # the configured header credentials were refused (401/403)
    PERMANENT = "permanent"      # bad URL, non-MCP endpoint, missing command, wrong native addon


class Park(Enum):
    """Why a server stopped retrying; decides which wakes revive it and whether it self-probes."""

    TRANSIENT = "transient"              # retry budget spent
    PERMANENT = "permanent"
    AUTH = "auth"                        # revives on new tokens or a probe (never interactively)
    CREDENTIALS = "credentials"          # probes only once the credentials changed
    SINGLE_INSTANCE = "single_instance"  # another process holds the server's resource: no self-probe


class Wake(Enum):
    EXPLICIT = "explicit"        # reload, reconnect, OAuth recovery, a stale session or dead child seen by a call
    ON_DEMAND = "on_demand"      # a tool call found the server down
    DISCOVERY = "discovery"      # a discovery pass found the server without a session
    CREDENTIALS = "credentials"  # the token files or header inputs a credential park waits on changed


class Event(Enum):
    CONNECTED = "connected"  # handshake and tools/list done
    PROVEN = "proven"        # a keepalive, a tool call or the proof timer showed the session healthy
    ENDED = "ended"          # the live session ended for a reconnect (arg: True when it dropped on its own)
    RECYCLE = "recycle"      # an idle stdio session reached its lifetime limit (arg: reason)
    FAILED = "failed"        # the attempt or the session raised (arg: Failure)
    TIMER = "timer"          # ``deadline`` passed and the probe gates allow an attempt
    GATED = "gated"          # ``deadline`` passed but the probe gates refuse (disabled, credentials unchanged)
    WAKE = "wake"            # arg: Wake
    SHUTDOWN = "shutdown"


_FAILURE_PARK = {
    Failure.OAUTH: Park.AUTH,
    Failure.AUTH: Park.PERMANENT,
    Failure.CREDENTIALS: Park.CREDENTIALS,
    Failure.PERMANENT: Park.PERMANENT,
}
# An auth failure on a session that had proven healthy gets one reconnect before parking: the token
# may have been rotated under it (an app republishing its bearer, a refresh that raced the call).
_GRACE_FAILURES = frozenset({Failure.OAUTH, Failure.AUTH})
# Parks a tool call may revive on its own; the rest wait for a person, new credentials or the probe.
_ON_DEMAND_PARKS = frozenset({Park.TRANSIENT})
# Parks a discovery pass revives once (until a revival has failed since parking).
_DISCOVERY_PARKS = frozenset({Park.TRANSIENT, Park.PERMANENT})


def jittered(seconds: float) -> float:
    return max(0.0, seconds * random.uniform(1.0 - JITTER, 1.0 + JITTER))


def probe_interval(probes: int) -> float:
    return PROBE_INTERVAL if probes <= 0 else min(PROBE_INTERVAL * 2 ** probes, PROBE_INTERVAL_MAX)


@dataclass
class Lifecycle:
    """State plus the counters the table reads. Mutated only through :meth:`handle`."""

    single_instance: bool = False
    jitter: Callable[[float], float] = jittered
    state: State = State.CONNECTING
    deadline: Optional[float] = None   # clock time of the next TIMER; None while CONNECTING/LIVE or waiting on a wake
    park: Optional[Park] = None        # set from parking until the session proves healthy again
    gate: Any = None                   # credential fingerprint a park waits on; the task compares it
    ever_connected: bool = False
    proven: bool = False
    retries: int = 0
    backoff: float = 1.0
    probes: int = 0                    # revivals since parking; doubles the probe interval
    grace_used: bool = False
    interactive: bool = True           # False for an attempt the self-probe started: no OAuth prompt
    recycled: Optional[str] = None     # why an idle stdio session was closed, until the next attempt settles
    attempts: int = 0                  # attempts started (monotonic): a waiter's "has a newer attempt settled"
    failures: int = 0                  # attempts failed (monotonic)
    changes: int = 0                   # state changes (monotonic): "has it moved since I asked"

    def accepts(self, wake: Wake) -> bool:
        state = self.state
        if state is State.LIVE:
            return wake is Wake.EXPLICIT
        if state is State.RECYCLED:
            return True
        if state is State.BACKOFF:
            return wake is not Wake.DISCOVERY or self.probes == 0
        if state is not State.PARKED:
            return False
        if wake in (Wake.EXPLICIT, Wake.CREDENTIALS):
            return True
        if wake is Wake.ON_DEMAND:
            return self.park in _ON_DEMAND_PARKS
        return self.park in _DISCOVERY_PARKS and self.probes == 0

    def handle(self, event: Event, now: float, arg: Any = None, *, gate: Any = None) -> tuple[State, State]:
        """Apply *event* at clock time *now*; returns ``(before, after)``. Pairs absent from the
        table leave the state unchanged."""
        before = self.state
        step = TRANSITIONS.get((before, event))
        if step is not None:
            self.state = step(self, now, arg, gate)
            self.changes += self.state is not before
        return before, self.state

    def _budget(self) -> int:
        return RECONNECT_BUDGET if self.ever_connected else INITIAL_BUDGET


def _start_attempt(lc: Lifecycle, *, interactive: bool) -> State:
    lc.deadline = None
    lc.gate = None
    lc.interactive = interactive
    lc.attempts += 1
    return State.CONNECTING


def _backoff(lc: Lifecycle, now: float) -> State:
    lc.deadline = now + lc.jitter(lc.backoff)
    return State.BACKOFF


def _park(lc: Lifecycle, now: float, park: Park, gate: Any = None) -> State:
    lc.park = park
    lc.gate = gate
    lc.deadline = None if park is Park.SINGLE_INSTANCE else now + probe_interval(lc.probes)
    return State.PARKED


def _connected(lc: Lifecycle, now: float, _arg: Any, _gate: Any) -> State:
    if not lc.ever_connected:
        lc.retries = 0
    lc.ever_connected = True
    lc.proven = False
    lc.recycled = None
    return State.LIVE


def _proven(lc: Lifecycle, now: float, _arg: Any, _gate: Any) -> State:
    lc.proven = True
    lc.retries = 0
    lc.backoff = 1.0
    lc.park = None
    lc.probes = 0
    lc.grace_used = False
    lc.interactive = True
    return State.LIVE


def _ended(lc: Lifecycle, now: float, dropped: Any, _gate: Any) -> State:
    """The session ended for a reconnect and one starts at once. Only an unproven session that
    dropped on its own is charged: one that keeps doing so is a crash loop and parks once the budget
    is spent. A reconnect someone asked for (reload, a recovery) is never charged, or a reload right
    after a revival would park the server it was meant to bring back."""
    if lc.proven or not dropped:
        lc.retries = 0 if lc.proven else lc.retries
        lc.backoff = 1.0
    else:
        lc.retries += 1
        if lc.retries > RECONNECT_BUDGET:
            return _park(lc, now, Park.TRANSIENT)
    return _start_attempt(lc, interactive=True)


def _recycle(lc: Lifecycle, now: float, reason: Any, _gate: Any) -> State:
    lc.recycled = str(reason)
    lc.deadline = None
    return State.RECYCLED


def _failed(lc: Lifecycle, now: float, failure: Any, gate: Any) -> State:
    lc.failures += 1
    lc.recycled = None
    if failure is not Failure.TRANSIENT:
        if failure in _GRACE_FAILURES and lc.proven and not lc.grace_used:
            lc.grace_used = True
            lc.retries = 0
            lc.backoff = 1.0
            lc.deadline = now + lc.jitter(GRACE_DELAY)
            return State.BACKOFF
        return _park(lc, now, _FAILURE_PARK[failure], gate)
    lc.retries += 1
    if lc.retries > lc._budget():
        single = lc.single_instance and not lc.ever_connected
        return _park(lc, now, Park.SINGLE_INSTANCE if single else Park.TRANSIENT)
    return _backoff(lc, now)


def _backoff_timer(lc: Lifecycle, now: float, _arg: Any, _gate: Any) -> State:
    lc.backoff = min(lc.backoff * 2, BACKOFF_MAX)
    return _start_attempt(lc, interactive=lc.interactive)


def _revive(lc: Lifecycle, *, interactive: bool) -> State:
    """Leave PARKED for one attempt; a failure parks again at once (the budget starts spent)."""
    lc.probes += 1
    lc.retries = lc._budget()
    lc.backoff = 1.0
    return _start_attempt(lc, interactive=interactive)


def _probe(lc: Lifecycle, now: float, _arg: Any, _gate: Any) -> State:
    return _revive(lc, interactive=False)


def _gated(lc: Lifecycle, now: float, _arg: Any, _gate: Any) -> State:
    lc.deadline = now + probe_interval(lc.probes)
    return State.PARKED


def _wake(lc: Lifecycle, now: float, wake: Any, _gate: Any) -> State:
    if not lc.accepts(wake):
        return lc.state
    if lc.state is State.PARKED:
        return _revive(lc, interactive=True)
    lc.backoff = 1.0
    return _start_attempt(lc, interactive=True)


def _shutdown(lc: Lifecycle, now: float, _arg: Any, _gate: Any) -> State:
    lc.deadline = None
    return State.CLOSED


_Step = Callable[[Lifecycle, float, Any, Any], State]

TRANSITIONS: dict[tuple[State, Event], _Step] = {
    (State.CONNECTING, Event.CONNECTED): _connected,
    (State.CONNECTING, Event.FAILED): _failed,
    (State.LIVE, Event.PROVEN): _proven,
    (State.LIVE, Event.ENDED): _ended,
    (State.LIVE, Event.RECYCLE): _recycle,
    (State.LIVE, Event.FAILED): _failed,
    (State.BACKOFF, Event.TIMER): _backoff_timer,
    (State.BACKOFF, Event.WAKE): _wake,
    (State.PARKED, Event.TIMER): _probe,
    (State.PARKED, Event.GATED): _gated,
    (State.PARKED, Event.WAKE): _wake,
    (State.RECYCLED, Event.WAKE): _wake,
    **{(state, Event.SHUTDOWN): _shutdown for state in State if state is not State.CLOSED},
}
