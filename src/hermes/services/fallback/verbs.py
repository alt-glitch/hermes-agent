"""`hermes fallback list|add|remove|clear` with `main`'s screens.

`add` runs `hermes model`'s flow on this terminal, reads the route it chose from `config.yaml`, and puts the
primary route back (config `model` and `auth.json`'s `active_provider`) whatever the picker did, also when it
was cancelled or raised; what else the picker saved (a key in `.env`, a sign-in) stays.
"""

import sys
from collections.abc import Mapping
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.model.credentials import AuthStore
from hermes.services.fallback.chain import (
    DOCS,
    Say,
    entries,
    line,
    plain,
    primary,
    read,
    route_entry,
    same_deployment,
    say_chain,
    say_dropped,
    say_empty,
    write,
)
from hermes.services.setup.changes import DropValue, SetTree, Stamp
from hermes.services.setup.files import Files

_ABSENT = object()


def show(home: Path, environ: Mapping[str, str], say: Say) -> int:
    found = read(home, environ)
    if say_empty(found, "  No fallback providers configured.", say):
        say("  Add one with:  hermes fallback add\n")
        return 0
    say("")
    if (named := primary(found.config)) is not None:
        say(f"  Primary:   {named}\n")
    say_chain("Fallback chain", found.chain, say)
    if found.dropped:
        say_dropped(found.dropped, len(found.chain), say)
    say("  Tried in order when the primary fails (rate-limit, 5xx, connection errors).")
    say(f"  Docs: {DOCS}\n")
    return 0


def remove(home: Path, environ: Mapping[str, str], say: Say) -> int:
    from hermes.services.setup.menu import Choice

    found = read(home, environ)
    if say_empty(found, "  No fallback providers configured — nothing to remove.", say):
        return 0
    chain = list(found.chain)
    picked = Choice("Select a fallback to remove:", [line(entry) for entry in chain] + ["Cancel"]).pick()
    if not isinstance(picked, int) or not 0 <= picked < len(chain):
        say("\n  Cancelled — no change.")
        return 0
    gone = chain.pop(picked)
    write(home, chain)
    say(f"\n  Removed fallback: {line(gone)}")
    say(f"  Chain is now {entries(len(chain))} long.\n" if chain else "  Fallback chain is now empty.\n")
    return 0


def clear(home: Path, environ: Mapping[str, str], say: Say) -> int:
    found = read(home, environ)
    if say_empty(found, "  No fallback providers configured — nothing to clear.", say):
        return 0
    say("")
    say_chain("Current fallback chain", found.chain, say)
    try:
        answer = input("  Clear all entries? [y/N]: ").strip().lower()
    except KeyboardInterrupt, EOFError:
        say("\n  Cancelled.")
        return 0
    if answer not in ("y", "yes"):
        say("  Cancelled — no change.")
        return 0
    write(home, [])
    say("\n  Fallback chain cleared.\n")
    return 0


# -- add ----------------------------------------------------------------------------------------------------


def add(home: Path, environ: Mapping[str, str], say: Say) -> int:
    from hermes.services.setup import commands, terminal
    from hermes.services.setup.wizard import Request

    if not sys.stdin.isatty():
        print("Error: 'hermes fallback add' requires an interactive terminal.\n"
              "It cannot be run through a pipe or non-interactive subprocess.\n"
              "Run it directly in your terminal instead.", file=sys.stderr)
        return 1
    store = ConfigStore(home)
    model_before = store.user().get("model", _ABSENT)
    active_before = _active_provider(home)
    say("\n  Adding a fallback provider.  The picker below is the same one used by\n"
        "  `hermes model` — select the provider + model you want as a fallback.\n")
    try:
        done = terminal.run(commands.start(home, environ, Request.MODEL), commands.terminal_sign_in(home, environ))
        chosen = route_entry(store.user().get("model"))
    finally:
        _restore(home, model_before, active_before)
    if done.code:
        return done.code
    if chosen is None:
        say("\n  No fallback added.")
        return 0
    before = route_entry(model_before)
    if before is not None and same_deployment(before, chosen):
        say(f"\n  Selected model matches the current primary ({line(chosen)}).")
        say("  A provider cannot be a fallback for itself — no change.")
        return 0
    chain = list(read(home, environ).chain)
    if any(same_deployment(entry, chosen) for entry in chain):
        say(f"\n  {line(chosen)} is already in the fallback chain — skipped.")
        return 0
    chain.append(chosen)
    write(home, chain)
    say(f"\n  Added fallback: {line(chosen)}")
    say(f"  Chain is now {entries(len(chain))} long.\n")
    say("  Run `hermes fallback list` to view, or `hermes fallback remove` to delete.")
    return 0


def _active_provider(home: Path) -> object:
    return AuthStore.at(home).read().data.get("active_provider", _ABSENT)


def _restore(home: Path, model_before: object, active_before: object) -> None:
    """The primary route as it was: config `model` (written only if the picker changed it; the file is saved
    and stamped either way, as `main` saves it) and `auth.json`'s `active_provider` (absent stays absent)."""
    changed = ConfigStore(home).user().get("model", _ABSENT) != model_before
    if not changed:
        Files(home).apply(Stamp())
    elif model_before is _ABSENT:
        Files(home).apply(DropValue(("model",)), Stamp())
    else:
        Files(home).apply(SetTree(("model",), plain(model_before)))
    if _active_provider(home) == active_before:
        return

    def put_back(document: dict[str, object]) -> None:
        if active_before is _ABSENT:
            document.pop("active_provider", None)
        else:
            document["active_provider"] = active_before

    AuthStore.at(home).transact(put_back)

