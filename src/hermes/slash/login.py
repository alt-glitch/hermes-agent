"""`/login` in a chat (`main`'s gateway `_handle_login_command`): a guest Hermes signs in with a Nous account from
a direct message, keeping its connectors.

Built here: the answers that need no sign-in attempt, in `main`'s order and words: a chat that is not a direct
message (or a platform `main` never signs in from), a sender who is not an operator, and a profile already holding
a signed-in account (`free_tier.signed_in_account`, `main`'s `holds_signed_in_account`). Not built: starting the
device-code attempt and reporting it in the chat (`main`'s `run_sign_in`, one attempt per process); the rewrite has
no start/observe API a server can drive (asked of core in plans/core-v1.md), so that answers the not-built words.
"""

from typing import Protocol

from hermes.slash.dispatch import not_built
from hermes.slash.reply import Call, Host, Reply

# `main`'s hermes_cli/anon_sign_in.py constants (its chats answer them in English).
DM_ONLY = "Sign in from a direct message with Hermes."
NOT_ALLOWED = "Only an operator of this Hermes can sign it in."
ALREADY_SIGNED_IN = "Already signed in."


class ChatLogin(Host, Protocol):
    @property
    def admin(self) -> bool:
        """The sender is on the chat's admin list, or the chat has none."""
        ...

    def direct_message(self) -> bool:
        """A direct message with a chat id, on a platform a sign-in may start from."""
        ...

    def nous_account_signed_in(self) -> bool:
        """This profile holds a named Nous account still signed in (not a guest, not quarantined, not expiring)."""
        ...


def login_chat(call: Call[ChatLogin]) -> Reply:
    """`/login` in a chat."""
    if not call.host.direct_message():
        return Reply.say(DM_ONLY)
    if not call.host.admin:
        return Reply.say(NOT_ALLOWED)
    if call.host.nous_account_signed_in():
        return Reply.say(ALREADY_SIGNED_IN)
    return not_built(call.command.name)
