"""Report a transfer after sign-in or retry one on another explicit upgrade."""

from hermes.cli.commands.auth import pool
from hermes.cli.commands.auth.logins import places
from hermes.model.credentials.login import Console, handoff, transport

_RETRY = "To retry moving your free-tier apps, run `hermes auth upgrade` again in a few minutes."
_FAILURE = {
    "client_not_allowed": " This sign-in can't receive them. Sign in again with `hermes auth add nous`.",
    "account_locked": " This Nous account is locked.",
}


def lines(view: handoff.Outcome) -> list[str]:
    from hermes.tools.preview import app_title

    state = view.state
    if state in ("pending", "retrying"):
        return [_RETRY]
    if state == "failed":
        return ["Your free-tier apps could not be moved." + _FAILURE.get(view.error, "")]
    if state == "gone":
        return ["Your free-tier apps were probably moved already." if view.probably_moved
                else "Nothing left to move from the free tier."]
    if state != "claimed":
        return []
    where = view.email or "your account"
    moved = [app_title(slug) for slug in view.moved]
    dropped = [app_title(slug) for slug in view.dropped]
    kind = view.kind
    if kind in ("moved", "swapped") and moved:
        output = [f"Your apps moved to {where}: {', '.join(moved)}."]
    elif kind == "conflict":
        output = [f"{where} already had its own apps, so the free-tier apps stayed behind."]
    elif kind in ("none", "moved", "swapped"):
        output = ["There were no free-tier apps to move."]
    else:
        output = ["Any free-tier apps are in this account now."]
    if dropped:
        output.append(f"Reconnect in {where}: {', '.join(dropped)}.")
    return output


def report(auth: pool.Auth, terminal: Console) -> None:
    try:
        for view in handoff.transfer(auth.store, places(auth), transport(), terminal.now):
            for line in lines(view):
                terminal.say(line)
    except (OSError, ValueError, KeyboardInterrupt):
        # Sign-in was already committed. A failed transfer cannot undo it.
        terminal.say(_RETRY)
