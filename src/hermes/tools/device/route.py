"""Where a `device="user"` call goes: the route to the user's computer, the grants it holds, the errors it raises.

A **route** is the host's handle on one conversation's user device (the RPC server's sticky record of the Desktop
connection that declared it): the descriptor, whether that connection is live, and one `device.*` request round trip
to it alone. The grants are the Desktop's answers to `device.authorize`: a `session` grant reused until it expires
or the app refuses it, a `once` grant per call (released when the call ends, kept while a background process it
started is still read).
"""

import threading
import time
from collections.abc import Callable
from typing import Protocol

from hermes.core.json import JsonMapping
from hermes.core.units import Seconds, seconds
from hermes.tools.device.descriptor import UserDevice

NOT_RUN_PREFIX = "[the user's computer did not run this"
"""How a `device.exec` the app never ran begins (refused, no grant, nothing answered): never a process's output."""

NOT_RUN_EXIT = 126
"""The exit code of an exec the app refused or could not start (the command never ran)."""

_RENEW_TIMEOUT_S = seconds(600)  # an Ask-every-time card waits for the person
_SESSION_TTL_S = 12 * 3600.0


class DeviceRequestError(Exception):
    """A `device.*` request the app refused or could not run: `code` from the wire (4403 refused, 4404 another
    device, 4500 could not run), 0 when nothing answered."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


class GrantBook:
    """The grants a route holds past one tool call: the chat's `session` grant and grants kept for background
    processes, whose output is read after the call that started them returned."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._session: tuple[str, float] | None = None
        self._kept: list[str] = []

    def session_grant(self) -> str | None:
        with self._lock:
            if self._session is None or self._session[1] <= self._clock():
                self._session = None
                return None
            return self._session[0]

    def keep_session(self, grant: str, expires_in_s: object) -> None:
        ttl = float(expires_in_s) if isinstance(expires_in_s, int) and expires_in_s > 0 else _SESSION_TTL_S
        with self._lock:
            self._session = (grant, self._clock() + ttl)

    def keep_for_background(self, grant: str) -> None:
        with self._lock:
            if grant not in self._kept:
                self._kept.append(grant)

    def standing(self) -> str | None:
        """A grant for work outside any tool call (a background process's output poll)."""
        session = self.session_grant()
        with self._lock:
            return session or (self._kept[-1] if self._kept else None)

    def drop(self, grant: str | None = None) -> None:
        """Forget *grant* (the app refused it), or every grant (the user changed the setting)."""
        with self._lock:
            if grant is None or (self._session and self._session[0] == grant):
                self._session = None
            self._kept = [] if grant is None else [kept for kept in self._kept if kept != grant]


class DeviceRoute(Protocol):
    """One conversation's user device, as the host keeps it."""

    @property
    def device(self) -> UserDevice: ...

    @property
    def grants(self) -> GrantBook: ...

    @property
    def withdrawn(self) -> bool:
        """The user turned the setting Off: the conversation keeps the device, nothing runs on it."""
        ...

    def connected(self) -> bool: ...

    def request(self, method: str, params: JsonMapping, *, timeout: Seconds,
                cancelled: Callable[[], bool]) -> JsonMapping:
        """One `device.*` round trip to the declaring connection alone (the host adds the owning profile). Raises
        `DeviceRequestError`; returns the app's result object."""
        ...


def renew_standing_grant(route: DeviceRoute, cancelled: Callable[[], bool] = lambda: False) -> str | None:
    """A fresh grant for work outside any tool call (a background command's polls and kill) once the app forgot the
    last one (a restart, a mode change, an expired once-grant): asked of the app, kept on the route."""
    if route.withdrawn or not route.connected():
        return None
    params = {"device_id": route.device.device_id, "tool": "process_manage",
              "summary": "Keep checking on a background command already running on your computer"}
    try:
        answer = route.request("device.authorize", params, timeout=_RENEW_TIMEOUT_S, cancelled=cancelled)
    except DeviceRequestError:
        return None
    grant = answer.get("grant") if not answer.get("denied") else None
    if not isinstance(grant, str) or not grant:
        return None
    if answer.get("scope") == "session":
        route.grants.keep_session(grant, answer.get("expires_in_s"))
    else:
        route.grants.keep_for_background(grant)
    return grant


class CallGrant:
    """The grant one `device="user"` tool call carries on each `device.exec`. Work the call left running (a
    background command's poller) asks `current()` after the call ended and gets None: it then runs on the route's
    standing grant instead."""

    def __init__(self, grant: str, reauthorize: Callable[[Callable[[], bool]], str | None] | None = None) -> None:
        self.grant = grant
        self.active = True
        self._reauthorize = reauthorize
        self._lock = threading.Lock()

    def current(self) -> str | None:
        return self.grant if self.active else None

    def reauthorize(self, cancelled: Callable[[], bool] = lambda: False) -> str | None:
        """A fresh grant for this call once the app refused its grant as unknown (an app restart): asked once; the
        card is withdrawn when *cancelled* turns true (the command timed out or was stopped)."""
        with self._lock:
            reauthorize, self._reauthorize = self._reauthorize, None
        if reauthorize is None or not self.active:
            return None
        fresh = reauthorize(cancelled)
        if fresh:
            self.grant = fresh
        return fresh


class DeviceCall:
    """What a `device="user"` call runs with: the route and the call's grant (on `ToolContext.device_call`)."""

    def __init__(self, route: DeviceRoute, grant: CallGrant) -> None:
        self.route, self.grant = route, grant
