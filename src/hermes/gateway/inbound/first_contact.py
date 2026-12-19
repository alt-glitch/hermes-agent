"""Who in a chat is a first contact (`main`'s gateway/run_turn_prepare.py `_hmwa_first_contact_notes`).

The engine asks for a conversation's note only before its first message (`AgentEngine.first_contact`, on its own
thread); the note is given only to a conversation this gateway recorded as a person's DM on a human platform (a
webhook is not one), and only while the profile has no other conversation stored (any surface's, ended ones
included: `main`'s `count_at_least(2)`). The words are `main`'s agent/onboarding.py: the offer to build a profile
of them once, latched as `onboarding.seen.profile_build_offered` in config.yaml; else, or with
`onboarding.profile_build: off`, a plain introduction. They ride after the person's words on the model's copy
(`Kind.FIRST_CONTACT`).
"""

import contextlib
import threading
from pathlib import Path

from hermes.core.config import layers
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.home import Home
from hermes.rpc.types import SessionId
from hermes.store.catalog import Catalog
from hermes.store.db import Database
from hermes.store.sessions import SessionFilter, SessionReader

# Shared by both notes so a real first-message task is never replaced by the intro (`main` 15a933865f).
_TASK_FIRST = (
    "If this message is itself a real request or task, DO THE TASK FIRST -- call "
    "whatever tools it needs -- and only then, in the closing sentences of that same "
    "reply, do what this note asks. Never let this note replace or skip work the user "
    "actually asked for. "
)
_LEAD = "This is the user's very first message ever. "

PLAIN_INTRO = (
    _LEAD + _TASK_FIRST + "What this note asks: briefly introduce yourself and mention that /help shows "
    "available commands, in one or two sentences."
)
"""The note's words when the offer is off or was already made (`main`'s PLAIN_INTRO_NOTE, its brackets the
envelope's now)."""

PROFILE_BUILD_OFFER = (
    _LEAD + _TASK_FIRST
    + "What this note asks: after a one-sentence introduction (mention /help "
    "shows commands), OFFER — do not assume — to build a short profile of them so you can be more useful, and "
    "explain they can decline or do it later. If and ONLY IF they accept:\n"
    "  1. Ask for whatever they're comfortable sharing (name, what they do, how they like you to work). "
    "Volunteered facts come first.\n"
    "  2. Before ANY external lookup, say what you intend to look up and get explicit consent for that step. Never "
    "read their connected accounts (email, calendar, etc.) silently — ask each time.\n"
    "  3. With consent, you may use web_search to confirm public details (e.g. employer, public profiles) from the "
    "data points they gave.\n"
    "  4. Save each confirmed, durable fact with the memory tool using target=\"user\" — keep entries compact and "
    "high-signal.\n"
    "If they decline at any point, stop immediately and continue normally. Keep the whole exchange light and "
    "conversational, not an interrogation."
)
"""The one-time offer (`main`'s profile_build_directive)."""

OFFERED = ("onboarding", "seen", "profile_build_offered")


class FirstContact:
    """The note for one profile's first contact. `note` loads, checks and latches as one claim under this owner's
    lock, so two first contacts at once get the offer once (`main` dbcbdec361)."""

    def __init__(self, home: Path) -> None:
        self._config = ConfigStore(home)
        self._lock = threading.Lock()

    def note(self) -> str:
        """The offer, latched, unless `onboarding.profile_build` is "off" or it was made before: then the intro.
        A config.yaml that does not parse reads as empty, as `main`'s fail-open load does (the offer, never written
        into the unreadable file); an unwritable one still gets the offer (`main`'s best-effort `mark_seen`)."""
        with self._lock:
            try:
                user = self._config.user()
            except Unreadable:
                return PROFILE_BUILD_OFFER
            mode = layers.get(user, "onboarding", "profile_build")
            if (isinstance(mode, str) and mode.strip().lower() == "off") or layers.get(user, *OFFERED):
                return PLAIN_INTRO
            with contextlib.suppress(OSError, ValueError, Unreadable):
                self._config.set(OFFERED, True)
            return PROFILE_BUILD_OFFER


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
