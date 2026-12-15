"""Who in a chat is a first contact (`main`'s gateway/run_turn_prepare.py `_hmwa_first_contact_notes`).

The engine asks for a conversation's note only before its first message (`AgentEngine.first_contact`, on its own
thread); the note is given only to a conversation this gateway recorded as a person's DM on a human platform (a
webhook is not one), and only while the profile has no other conversation stored (any surface's, ended ones
included: `main`'s `count_at_least(2)`). The words and the one-time offer are `hermes.agent.onboarding`'s.
"""

import threading

from hermes.agent.onboarding import FirstContact
from hermes.core.home import Home
from hermes.rpc.types import SessionId
from hermes.store.catalog import Catalog
from hermes.store.db import Database
from hermes.store.sessions import SessionFilter, SessionReader

NOT_HUMAN = frozenset({"webhook"})
"""Platforms whose chats no person starts (`main`: LOCAL and WEBHOOK; the local surfaces are not the gateway's)."""

_EVERY_ROW = SessionFilter(include_archived=True, listable_only=False)


class FirstContacts:
    """One profile's first contacts. `bind` gives it the profile's store once the server exists; until then, and
    for any conversation `dm` did not record, `note` is None."""

    def __init__(self, home: Home) -> None:
        self._onboarding = FirstContact(home.path)
        self._dms: set[SessionId] = set()
        self._lock = threading.Lock()
        self._state: Database | None = None

    def bind(self, state: Database) -> None:
        self._state = state

    def dm(self, session: SessionId, platform: str) -> None:
        """A person's DM is about to be handed to *session* while it may have no message yet."""
        if platform not in NOT_HUMAN:
            with self._lock:
                self._dms.add(session)

    def note(self, session: SessionId) -> str | None:
        """The note for *session*'s first message, or None (asked once per conversation, by the engine)."""
        with self._lock:
            if session not in self._dms:
                return None
            self._dms.discard(session)
        state = self._state
        if state is None:
            return None
        own = 1 if Catalog(state).get(session) is not None else 0
        if SessionReader(state).count(_EVERY_ROW) > own:
            return None
        return self._onboarding.note()
