"""Manage a profile's fallback chain through the primary model picker.

A selected route is captured in memory. Only an explicit sign-in can change the active
login, and its previous value is restored even if the user leaves the picker early.
"""

import sys

from hermes.cli.commands.fallback.chain import (
    DOCS,
    Read,
    entries,
    line,
    primary,
    read,
    route_entry,
    same_deployment,
    say_chain,
    say_dropped,
    say_empty,
    write,
)
from hermes.cli.context import Context
from hermes.core.config.store import Unreadable
from hermes.model.credentials import AuthStore
from hermes.model.fallback import chain_entries
from hermes.services.setup import commands, terminal
from hermes.services.setup.changes import SetRoute, Stamp
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Wizard
from hermes.services.setup.menu import Choice
from hermes.services.setup.steps import Answer, Line, SignIn
from hermes.services.setup.wizard import model_only

_ABSENT = object()


def show(ctx: Context) -> int:
    found = read(ctx.home.path, ctx.environ)
    if say_empty(found, "  No fallback providers configured.", print):
        print("  Add one with:  hermes fallback add\n")
        return 0
    print()
    if (named := primary(found.config)) is not None:
        print(f"  Primary:   {named}\n")
    say_chain("Fallback chain", found.chain, print)
    if found.dropped:
        say_dropped(found.dropped, len(found.chain), print)
    print("  Tried in order when the primary fails (rate-limit, 5xx, connection errors).")
    print(f"  Docs: {DOCS}\n")
    return 0


def _save(ctx: Context, found: Read, chain: list[dict[str, object]]) -> bool:
    try:
        write(ctx.home.path, found, chain)
    except (OSError, Unreadable, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return False
    return True


def remove(ctx: Context) -> int:
    found = read(ctx.home.path, ctx.environ)
    if say_empty(found, "  No fallback providers configured — nothing to remove.", print):
        return 0
    labels = [line(entry) for entry in found.chain]
    picked = Choice("Select a fallback to remove:", [*labels, "Cancel"]).pick()
    if not isinstance(picked, int) or not 0 <= picked < len(labels):
        print("\n  Cancelled — no change.")
        return 0
    chain = list(chain_entries(found.config, raw=found.raw))
    chain.pop(picked)
    if not _save(ctx, found, chain):
        return 1
    print(f"\n  Removed fallback: {labels[picked]}")
    print(f"  Chain is now {entries(len(chain))} long.\n" if chain else "  Fallback chain is now empty.\n")
    return 0


def clear(ctx: Context) -> int:
    found = read(ctx.home.path, ctx.environ)
    if say_empty(found, "  No fallback providers configured — nothing to clear.", print):
        return 0
    print()
    say_chain("Current fallback chain", found.chain, print)
    try:
        answer = input("  Clear all entries? [y/N]: ").strip().lower()
    except KeyboardInterrupt, EOFError:
        print("\n  Cancelled.")
        return 0
    if answer not in ("y", "yes"):
        print("  Cancelled — no change.")
        return 0
    if not _save(ctx, found, []):
        return 1
    print("\n  Fallback chain cleared.\n")
    return 0


def _sign_in(ctx: Context, ask: SignIn) -> Answer:
    """Retain new credentials but leave the primary login selection as it was."""
    store = AuthStore.at(ctx.home.path)
    before = store.read().data.get("active_provider", _ABSENT)

    def restore(document: dict[str, object]) -> None:
        if document.get("active_provider") != ask.provider:
            return
        if before is _ABSENT:
            document.pop("active_provider", None)
        else:
            document["active_provider"] = before

    try:
        return commands.terminal_sign_in(ctx.home.path, ctx.environ)(ask)
    finally:
        if store.read().data.get("active_provider") == ask.provider and before != ask.provider:
            store.transact(restore)


def add(ctx: Context) -> int:
    if not sys.stdin.isatty():
        print("Error: 'hermes fallback add' requires an interactive terminal.\n"
              "It cannot be run through a pipe or non-interactive subprocess.\n"
              "Run it directly in your terminal instead.", file=sys.stderr)
        return 1
    print("\n  Adding a fallback provider.  The picker below is the same one used by\n"
          "  `hermes model` — select the provider + model you want as a fallback.\n")
    selected: list[SetRoute] = []
    run = Ctx(ctx.home.path, ctx.environ)
    files = Files(ctx.home.path, select_route=selected.append)
    wizard = Wizard(run, model_only(run, files), cancelled=(Line("  No change."),))
    done = terminal.run(wizard, lambda ask: _sign_in(ctx, ask))
    files.apply(Stamp())
    if done.code:
        return done.code
    found = read(ctx.home.path, ctx.environ)
    before = route_entry(found.raw.get("model"))
    chosen = before
    if selected:
        route = selected[-1]
        chosen = route_entry({"provider": route.provider, "model": route.model,
                              "base_url": route.base_url, "api_mode": route.api_mode})
    if chosen is None:
        print("\n  No fallback added.")
        return 0
    if before is not None and same_deployment(before, chosen):
        print(f"\n  Selected model matches the current primary ({line(chosen)}).")
        print("  A provider cannot be a fallback for itself — no change.")
        return 0
    if any(same_deployment(entry, chosen) for entry in found.chain):
        print(f"\n  {line(chosen)} is already in the fallback chain — skipped.")
        return 0
    chain = [*chain_entries(found.config, raw=found.raw), chosen]
    if not _save(ctx, found, chain):
        return 1
    print(f"\n  Added fallback: {line(chosen)}")
    print(f"  Chain is now {entries(len(chain))} long.\n")
    print("  Run `hermes fallback list` to view, or `hermes fallback remove` to delete.")
    return 0


__all__ = ["add", "chain", "check", "clear", "remove", "show"]
