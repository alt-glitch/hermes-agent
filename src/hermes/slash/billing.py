"""`/billing` in a chat (`main`'s gateway `_handle_billing_command`): bare and `topup` show the Nous balance and the
top-up link, `upgrade` links the plan page, anything else answers the usage line.

Built here: the usage line and the signed-out answer (`main` checks the stored Nous token before any portal call).
Not built: a signed-in account's balance and plan replies. `main` renders them from the portal's account and
subscription reads (`agent/account_usage_nous.build_credits_view`, `agent/subscription_view`); the rewrite has no
such view yet (asked of core in plans/core-v1.md), so a signed-in account gets the plain not-built words rather
than lines `main` never printed.
"""

from typing import Protocol

from hermes.slash.dispatch import not_built
from hermes.slash.reply import Call, Host, Reply

SUBCOMMANDS = frozenset({"", "topup", "upgrade"})


class NousAccount(Host, Protocol):
    def nous_signed_in(self) -> bool:
        """Whether this profile holds a Nous access token (`main`'s `_nous_logged_in`: a local read, no network;
        an unreadable store reads as signed out)."""
        ...


def billing_chat(call: Call[NousAccount]) -> Reply:
    """`/billing [topup|upgrade]` in a chat."""
    t = call.host.strings
    if call.args.strip().lower() not in SUBCOMMANDS:
        return Reply.say(t("gateway.topup.billing_usage"))
    if not call.host.nous_signed_in():
        return Reply.say(t("gateway.credits.not_logged_in"))
    return not_built(call.command.name)
