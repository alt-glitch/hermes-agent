"""Report a transfer after sign-in or retry one on another explicit upgrade."""

from hermes.cli.commands.auth import pool
from hermes.cli.commands.auth.logins import places
from hermes.model.credentials.login import Console, handoff, transport


def lines(view: handoff.Outcome) -> list[str]:
    from hermes.tools.preview import app_title

    return handoff.lines(view, app_title)


def report(auth: pool.Auth, terminal: Console) -> None:
    try:
        for view in handoff.transfer(auth.store, places(auth), transport(), terminal.now):
            for line in lines(view):
                terminal.say(line)
    except (OSError, ValueError, KeyboardInterrupt):
        # Sign-in was already committed. A failed transfer cannot undo it.
        terminal.say(handoff.RETRY)
