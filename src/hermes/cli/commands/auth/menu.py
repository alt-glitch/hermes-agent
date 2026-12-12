"""`hermes auth` with no action: every pool, then a menu to add, remove, reset or pick a strategy."""

from types import SimpleNamespace
from typing import TYPE_CHECKING

from hermes.cli.commands.auth import pool as pool
from hermes.cli.commands.auth.pool import Exit
from hermes.model.credentials import providers as known

if TYPE_CHECKING:
    pass

STRATEGIES = {
    "fill_first": "Use first key until exhausted, then next",
    "round_robin": "Cycle through keys evenly",
    "least_used": "Always pick the least-used key",
    "random": "Random selection",
}
# Provider spellings `main`'s menu does not list (aliases of listed ids).
UNLISTED = frozenset()


def menu(auth: pool.Auth, args: pool.Args) -> None:
    from hermes.cli.commands.auth import list_pools
    from hermes.cli.commands.auth.add import ask

    print("Credential Pool Status")
    print("=" * 50)
    list_pools(auth, SimpleNamespace(provider=None))
    print()
    choices = (
        "Add a credential",
        "Remove a credential",
        "Reset cooldowns for a provider",
        "Set rotation strategy for a provider",
        "Exit",
    )
    print("What would you like to do?")
    for number, choice in enumerate(choices, 1):
        print(f"  {number}. {choice}")
    handler = {"1": _add, "2": _remove, "3": _reset, "4": _strategy}.get(ask("\nChoice: ") or "")
    if handler is not None:
        handler(auth)


def _pick(auth: pool.Auth, prompt: str, *, stored: bool = False) -> str:
    from hermes.cli.commands.auth.add import ask

    names = sorted({*known.auth_ids(), "openrouter"} - UNLISTED)
    print(f"\nKnown providers: {', '.join(names)}")
    custom = [str(e["name"]).strip() for e in known.custom_entries(auth.config)]
    if custom:
        print(f"Custom endpoints: {', '.join(custom)}")
    raw = ask(f"{prompt}: ")
    if raw is None:
        raise Exit(code=0)
    if stored:
        return next(
            (k for k in pool.stored_keys(auth) if k.casefold() == raw.strip().casefold()),
            known.normalize(raw, auth.config),
        )
    return known.normalize(raw, auth.config)


def _add(auth: pool.Auth) -> None:
    from hermes.cli.commands.auth import add
    from hermes.cli.commands.auth.add import ask

    provider = _pick(auth, "Provider to add credential for")
    if not pool.is_known_pool(auth, provider):
        raise pool.unknown_provider(auth, provider)
    kind = "api_key"
    if provider in add.OAUTH_CAPABLE:
        print(f"\n{provider} supports both API keys and OAuth login.")
        print("  1. API key (paste a key from the provider dashboard)")
        print("  2. OAuth login (authenticate via browser)")
        answer = ask("Type [1/2]: ")
        if answer is None:
            return
        kind = "oauth" if answer == "2" else kind
    label = ask("Label / account name (optional): ")
    if label is None:
        return
    add.add(
        auth,
        SimpleNamespace(
            provider=provider,
            auth_type=kind,
            label=label or None,
            api_key=None,
            portal_url=None,
            inference_url=None,
            client_id=None,
            scope=None,
            no_browser=False,
            timeout=None,
            insecure=False,
            ca_bundle=None,
            priority=None,
        ),
    )


def _remove(auth: pool.Auth) -> None:
    import time

    from hermes.cli.commands.auth import remove
    from hermes.cli.commands.auth.add import ask

    provider = _pick(auth, "Provider to remove credential from", stored=True)
    rows = pool.load(auth, provider)
    if not rows:
        print(f"No credentials for {provider}.")
        return
    now = time.time()
    for number, row in enumerate(rows, 1):
        print(
            f"  #{number}  {row.raw.get('label') or row.source!s:25s} {pool.auth_type(row):10s} {row.source}"
            f"{pool.format_status(row, now)} [id:{row.id}]"
        )
    raw = ask("Remove #, id, or label (blank to cancel): ")
    if raw:
        remove(auth, SimpleNamespace(provider=provider, target=raw))


def _reset(auth: pool.Auth) -> None:
    from hermes.cli.commands.auth import reset

    reset(auth, SimpleNamespace(provider=_pick(auth, "Provider to reset cooldowns for", stored=True), target=None))


def _strategy(auth: pool.Auth) -> None:
    from hermes.cli.commands.auth.add import ask
    from hermes.core.config.store import ConfigStore
    from hermes.model.credentials import Strategy

    provider = _pick(auth, "Provider to set strategy for")
    current = Strategy.from_config(auth.config, provider)
    names = list(STRATEGIES)
    print(f"\nCurrent strategy for {provider}: {current}")
    print()
    for number, name in enumerate(names, 1):
        print(f"  {number}. {name:15s} — {STRATEGIES[name]}{' ←' if name == current else ''}")
    raw = ask("\nStrategy [1-4]: ")
    if not raw:
        return
    try:
        chosen = names[int(raw) - 1]
    except ValueError, IndexError:
        print("Invalid choice.")
        return
    ConfigStore(auth.home).set(("credential_pool_strategies", provider), chosen)
    print(f"Set {provider} strategy to: {chosen}")
