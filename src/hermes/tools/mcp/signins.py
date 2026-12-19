"""Browser sign-ins in progress, by id, for a surface that cannot hold the waiting call open (`main`'s
tui_gateway/mcp_oauth_sessions.py: `mcp.servers.oauth.start/poll/cancel`).

A started sign-in is polled until it is approved or fails, so a refused or abandoned sign-in reaches the person
with its reason instead of a silent wait; a person who closes the dialog cancels it, which closes the callback
listener. As in `main`: one sign-in per server at a time, at most 12 waiting, and a record is forgotten 15 minutes
after it started. One owner holds a `SignIns` per backend process (one home); nothing here is module state.
"""

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from hermes.tools.mcp.client.oauth import Started, relay_redirect

__all__ = ["MAX_PENDING", "NOT_FOUND", "TTL", "WRONG_SERVER", "Busy", "Poll", "SignIns", "relay_redirect"]

type Outcome = Literal["pending", "approved", "error"]

TTL = 900.0
MAX_PENDING = 12
NOT_FOUND = "OAuth session not found or expired"
WRONG_SERVER = "server name mismatch for session"


class Busy(RuntimeError):
    """A sign-in for this server is already waiting, or too many are."""


@dataclass(frozen=True, slots=True)
class Poll:
    outcome: Outcome
    error: str = ""


@dataclass(frozen=True, slots=True)
class _Record:
    server: str
    started: Started
    at: float


class SignIns:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._records: dict[str, _Record] = {}
        self._starting: set[str] = set()  # servers whose sign-in is being set up (before it has an id)

    def start(self, server: str, begin: Callable[[], Started]) -> tuple[str, str]:
        """Begin a sign-in with `begin` (which opens the callback listener) and answer its id and browser link."""
        with self._lock:
            self._expire()
            waiting = [record.server for record in self._records.values() if not record.started.done.is_set()]
            if server in waiting or server in self._starting:
                raise Busy(f"MCP OAuth for '{server}' is already in progress")
            if len(waiting) + len(self._starting) >= MAX_PENDING:
                raise Busy("Too many MCP OAuth flows are already in progress")
            self._starting.add(server)
        session = secrets.token_urlsafe(24)
        started: Started | None = None
        try:
            started = begin()  # discovery and client registration: network, outside the lock
        finally:
            with self._lock:
                self._starting.discard(server)
                if started is not None:
                    self._records[session] = _Record(server, started, self._clock())
        return session, started.url

    def poll(self, session: str, server: str) -> Poll:
        record, problem = self._find(session, server)
        if record is None:
            return Poll("error", problem)
        if not record.started.done.is_set():
            return Poll("pending")
        if record.started.error:
            return Poll("error", record.started.error[0])
        return Poll("approved")

    def deliver(self, session: str, server: str, query: dict[str, str]) -> Poll:
        """The browser's redirect, caught by the client (`relay`); refused unless its state matches, and once."""
        record, problem = self._find(session, server)
        if record is None:
            return Poll("error", problem)
        if refused := record.started.deliver(query):
            return Poll("error", refused)
        return self.poll(session, server)

    def cancel(self, session: str, server: str) -> Poll:
        """End a sign-in still waiting for the browser; one that already ended keeps its outcome."""
        record, problem = self._find(session, server)
        if record is None:
            return Poll("error", problem)
        record.started.cancel()
        record.started.done.wait(5.0)  # the listener closes and the outcome is written
        return self.poll(session, server)

    def _find(self, session: str, server: str) -> tuple[_Record | None, str]:
        with self._lock:
            self._expire()
            record = self._records.get(session)
        if record is None:
            return None, NOT_FOUND
        if record.server != server:
            return None, WRONG_SERVER
        return record, ""

    def _expire(self) -> None:
        cutoff = self._clock() - TTL
        for session in [key for key, record in self._records.items() if record.at < cutoff]:
            self._records.pop(session).started.cancel()
