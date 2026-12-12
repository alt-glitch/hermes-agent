"""The first interactive `hermes` of a home with no provider: offer setup, or say how to configure.

`provider_configured` is `main`'s "is any provider usable" check on the files alone (no network, no
process spawned), so the desktop's `setup.status` and the chat entry can ask it cheaply: a provider key
in the environment or `.env` (or `OPENAI_BASE_URL` alone, for a local server), the login `auth.json`
marks active, or a `model` section that names a provider, a base URL or a key.
"""

import sys
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from hermes.services.setup.steps import Line
from hermes.services.setup.terminal import show

if TYPE_CHECKING:
    from hermes.core.home import Home

_ALWAYS = ("OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN", "OPENAI_BASE_URL",
           "NOUS_API_KEY")


def _key_names() -> frozenset[str]:
    from hermes.services.setup.model_setup import picker

    names = set(_ALWAYS)
    for facts in picker()["providers"].values():
        if facts.get("flow") == "api_key":
            names.update(str(name) for name in facts.get("keys") or ())
    return frozenset(names)


def provider_configured(home: Home, environ: Mapping[str, str]) -> bool:
    from hermes.core.config.store import ConfigStore
    from hermes.model import AuthStore

    names = _key_names()
    if any(environ.get(name, "").strip() for name in names):
        return True
    store = ConfigStore(home.path)
    env = store.env()
    if any((env.get(name) or "").strip().strip("'\"") for name in names):
        return True
    snapshot = AuthStore.at(home.path).read()
    if snapshot.rows("openrouter") or snapshot.active_provider:
        from hermes.model.routing import active_login, openrouter_pool_available

        if openrouter_pool_available(snapshot, environ):
            return True
        active = active_login(snapshot, environ)
        if active and (snapshot.provider_state(active) or snapshot.rows(active)):
            return True
    config = store.user()
    if snapshot.provider_state("nous"):
        from hermes.model.credentials import welcome

        if welcome.credential(snapshot, config) is not None:
            return True
    section = config.get("model")
    if isinstance(section, dict):
        provider = str(section.get("provider") or "").strip().lower()
        return provider not in ("", "auto") or any(str(section.get(k) or "").strip() for k in ("base_url", "api_key"))
    return False


def offer(home: Home, environ: Mapping[str, str], run_setup: Callable[[], int], *,
          interactive: bool | None = None, ask: Callable[[str], str] = input) -> int:
    """`main`'s first-run guard: the notice, then "Run setup now? [Y/n]" on a terminal (Enter runs
    setup), else the non-interactive guidance. Returns the exit status of the chat command."""
    from hermes.core.i18n import Strings

    interactive = sys.stdin.isatty() if interactive is None else interactive
    named = None if home.profile.is_default else str(home.profile)
    print()
    if named is not None:
        shown = _shown(home, environ)
        print(Strings("en", home.path)("shared.no_provider_for_profile", profile=named,
                                       config_path=f"{shown}/config.yaml"))
    else:
        print("It looks like Hermes isn't configured yet -- no API keys or providers found.")
    print()
    if named is None:
        print("  Run:  hermes setup\n")
    if not interactive:
        if named is None:
            from hermes.services.setup.flow import Ctx
            from hermes.services.setup.wizard import guidance

            ctx = Ctx(home.path, environ)
            guidance(ctx, "No interactive TTY detected for the first-run setup prompt.")
            show(ctx.take())
        return 1
    try:
        reply = ask("Run setup now? [Y/n] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        reply = "n"
    if reply in {"", "y", "yes"}:
        return run_setup()
    show((Line(""), Line("You can run 'hermes setup' at any time to configure.")))
    return 1


def _shown(home: Home, environ: Mapping[str, str]) -> str:
    from pathlib import Path

    account = environ.get("HOME") or str(Path.home())
    try:
        return "~/" + home.path.relative_to(account).as_posix()
    except ValueError:
        return str(home.path)
