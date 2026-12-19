"""`hermes usage`: the account-limits block of `/usage` without starting a session (`main`'s
`hermes_cli/subcommands/usage.py`): the configured provider's (or `--provider`'s) usage windows, plan and balance,
or one stderr line naming why there are none (exit 1, stdout empty). `--json` prints `main`'s document."""

import json
import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING

import httpx

from hermes.cli.commands.config import effective
from hermes.core.config.views import ModelSection
from hermes.core.home import account_home
from hermes.model import AuthStore
from hermes.model.credentials.oauth import Places, RefreshError, system_keychain
from hermes.services import account_usage

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.usage import Usage


def main(ctx: Context[Usage]) -> int:
    environ = effective.secrets(ctx)
    config = effective.config(ctx, "hermes usage", environ)
    provider = _requested(ctx.args.provider, config.data, environ)
    try:
        places = Places(ctx.home.path, account_home(ctx.environ), dict(environ), system_keychain())
        snapshot = account_usage.fetch(provider, environ, config.data, AuthStore.at(ctx.home.path), places)
    except account_usage.Unavailable as error:
        print(f"No account usage available for provider '{provider}': {error}.", file=sys.stderr)
        return 1
    except (httpx.HTTPError, OSError, ValueError, account_usage.AuthError, RefreshError) as error:
        print(f"No account usage available for provider '{provider}': the fetch failed: "
              f"{account_usage.describe(error)}.", file=sys.stderr)
        return 1
    if snapshot is None:
        why = ("no credential is configured for it" if account_usage.has_usage(provider)
               else "the provider has no usage endpoint")
        print(f"No account usage available for provider '{provider}': {why}.", file=sys.stderr)
        return 1
    if ctx.args.json:
        print(json.dumps(account_usage.document(snapshot), indent=2))
    else:
        print("\n".join(account_usage.lines(snapshot)))
    return 0


def _requested(explicit: str | None, config: Mapping[str, object], environ: Mapping[str, str]) -> str:
    """`main`'s `resolve_requested_provider`: the flag, then `model.provider`, then `HERMES_INFERENCE_PROVIDER`."""
    if explicit and explicit.strip():
        return explicit.strip().lower()
    named = ModelSection.of(config).provider
    if named.strip():
        return named.strip().lower()
    return environ.get("HERMES_INFERENCE_PROVIDER", "").strip().lower() or "auto"
