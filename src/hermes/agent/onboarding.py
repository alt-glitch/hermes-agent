"""The install's first-contact note (`main`'s agent/onboarding.py `first_contact_turn_note`).

The very first message a profile ever gets from a person carries a one-shot note on the model's copy, after the
person's words (`Kind.FIRST_CONTACT`): once, the offer to build a short profile of them (latched as
`onboarding.seen.profile_build_offered` in config.yaml); otherwise, or with `onboarding.profile_build: off`, a plain
introduction. Who counts as a first contact is the surface's call (the messaging gateway: a person's DM on a human
platform to a profile with no other conversation stored); the words and the latch are here, once.
"""

import contextlib
import threading
from pathlib import Path

from hermes.core.config import layers
from hermes.core.config.store import ConfigStore, Unreadable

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
