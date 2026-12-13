"""Show a cached low-disk estimate before the terminal takes over input."""

from typing import TYPE_CHECKING

from hermes.core.config import retention
from hermes.core.config.store import Unreadable
from hermes.core.owner import Background
from hermes.store.prune_advisor import Offer, offer

if TYPE_CHECKING:
    from hermes.cli.repl.conversation import Conversation


def offer_before_chat(conversation: Conversation, *, query: str | None, jobs: Background) -> None:
    """The cached estimate's question, if one is due; a stale estimate is refreshed on *jobs* (the REPL's)."""
    from hermes.cli.repl.consent import should_offer

    if not should_offer(conversation.home, conversation.environ, query=query,
                        ignore_user_config=conversation.launch.options.ignore_user_config):
        return
    current = offer(conversation.home.path, conversation.environ)
    if current is None:
        return
    if current.stale:
        jobs.thread("auto-prune-estimate", lambda _stop: current.refresh())
    if current.cached is not None:
        ask(current)


def ask(current: Offer) -> None:
    if current.cached is None:
        return
    print()
    for line in current.cached.lines()[:-1]:
        print("  " + line)
    try:
        answer = input("  Enable auto-prune? [y = enable / n = never prune, don't ask again "
                       "/ Enter = remind me later]: ")
    except (KeyboardInterrupt, EOFError):
        print()
        return
    try:
        match answer.strip().lower():
            case "y" | "yes":
                retention.save(current.owner, current.environ, True, offered_days=current.days)
                print("  ✓ sessions.auto_prune: true")
            case "n" | "no":
                retention.save(current.owner, current.environ, False, offered_days=current.days)
                print("  ✓ sessions.auto_prune: false. You won't be asked again.")
            case _:
                retention.later(current.owner, current.environ, offered_days=current.days)
                print("  Later. /autoprune on|off decides it any time.")
    except ValueError:
        print("  Session retention changed. Check /autoprune before deciding.")
    except (OSError, Unreadable):
        print("  " + retention.SAVE_FAILED)
