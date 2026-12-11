"""`hermes auth add <provider>`: a key pasted or passed, or a sign-in that adds the login as its own row.

Every added row is self-contained (it refreshes from its own pair), so a second account never
replaces the first. The pool is loaded first, as `main` does, so seeded rows count in the numbers
printed, and re-adding a credential lifts every suppression the user set for the provider.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

from hermes.cli.commands import _auth_pool as pool
from hermes.cli.commands._auth_pool import Exit
from hermes.model.credentials import providers as known

if TYPE_CHECKING:
    from hermes.plugins.signin import Found

OAUTH_CAPABLE = frozenset(
    {"anthropic", "nous", "openai-codex", "xai-oauth", "qwen-oauth", "minimax-oauth", "openrouter"}
)
OAUTH_DEFAULT = OAUTH_CAPABLE - {"openrouter"}


def ask(prompt: str, reader: Any = None) -> str | None:
    """The stripped answer, or None at end of input or Ctrl-C."""
    try:
        return (reader or input)(prompt).strip()
    except EOFError, KeyboardInterrupt:
        return None


def secret_prompt(prompt: str) -> str:
    import getpass

    return getpass.getpass(prompt)


def base_url_for(auth: pool.Auth, provider: str) -> str:
    if provider == "openrouter":
        return "https://openrouter.ai/api/v1"
    if provider.startswith(known.CUSTOM_PREFIX):
        entry = known.custom_entry(provider, auth.config)
        return str((entry or {}).get("base_url") or "").strip()
    row = known.auth_row(provider)
    return row.base_url if row else ""


def add(auth: pool.Auth, args: pool.Args) -> None:
    from hermes.cli.commands import _auth_status

    provider = pool.typed(auth, getattr(args, "provider", ""))
    if (plugin := _plugin_provider(auth, provider)) is not None:
        _add_plugin_login(auth, args, plugin)
        return
    if not pool.is_known_pool(auth, provider):
        if hint := _auth_status.left_core_hint(provider):
            raise Exit(f"Unknown provider '{provider}'. {hint}")
        raise pool.unknown_provider(auth, provider)
    custom = provider.startswith(known.CUSTOM_PREFIX)
    wanted = str(getattr(args, "auth_type", "") or "").strip().lower()
    wanted = (
        "api_key"
        if wanted == "api-key"
        else wanted or ("oauth" if provider in OAUTH_DEFAULT and not custom else "api_key")
    )
    rows = pool.load(auth, provider)
    if not custom:
        pool.unsuppress(auth, provider)
    adder = _add_key if wanted == "api_key" else _add_login
    added = adder(auth, args, provider, rows)
    priority = getattr(args, "priority", None)
    if priority is not None and added is not None:
        from hermes.cli.commands.auth import report_priority

        moved = pool.move_row(auth, provider, added.id, int(priority))
        if moved is not None:
            report_priority(auth, provider, moved, int(priority), "Placed", "at")


def _plugin_provider(auth: pool.Auth, provider: str) -> Found | None:
    """The enabled plugin provider *provider* names (`hermes.plugins.signin.Found`), when no built-in does."""
    if not provider or known.is_known(provider) or provider == "openrouter" or provider.startswith(known.CUSTOM_PREFIX):
        return None
    from hermes.core.home import Home
    from hermes.plugins import signin

    return signin.provider(Home.at(auth.home), auth.sources.environ, provider)


def _add_plugin_login(auth: pool.Auth, args: pool.Args, plugin: Found) -> None:
    """The plugin's own sign-in; what it returns is stored as a row of the provider's pool (`auth.json`)."""
    from hermes.plugins import signin

    provider = plugin.declared.id
    try:
        credential = signin.sign_in(plugin, _ArgsSignIn(args))
    except signin.SignInError as error:
        raise Exit(str(error)) from None
    except KeyboardInterrupt:
        raise Exit("Cancelled.") from None
    if any(row.secret == credential.secret for row in pool.load(auth, provider)):
        raise Exit(f"That credential is already in this profile's {provider} pool (`hermes auth list {provider}`).")
    label = str(getattr(args, "label", "") or "").strip()
    added, size = pool.add_row(auth, provider, signin.row_fields(plugin, credential, label))
    print(f'Added {provider} credential #{size}: "{added.label}"')


class _ArgsSignIn:
    """The terminal sign-in, answering the first secret prompt from `--api-key` when it was given."""

    def __init__(self, args: pool.Args) -> None:
        from hermes.plugins.signin import TerminalSignIn

        self._terminal = TerminalSignIn()
        self._given = str(getattr(args, "api_key", "") or "").strip()

    def show(self, text: str) -> None:
        self._terminal.show(text)

    def open(self, url: str) -> None:
        self._terminal.open(url)

    def ask(self, prompt: str, *, secret: bool = False) -> str:
        if secret and self._given:
            given, self._given = self._given, ""
            return given
        return self._terminal.ask(prompt, secret=secret)


def _add_key(auth: pool.Auth, args: pool.Args, provider: str, rows: list[pool.PoolRow]) -> pool.PoolRow:
    token = (getattr(args, "api_key", None) or "").strip() or ask("Paste your API key: ", secret_prompt) or ""
    if not token:
        raise Exit("No API key provided.")
    default = f"api-key-{len(rows) + 1}"
    label = (getattr(args, "label", None) or "").strip()
    if not label and sys.stdin.isatty():
        answer = ask(f"Label (optional, default: {default}): ")
        if answer is None:
            raise Exit("Cancelled; no credential added.")
        label = answer
    label = label or default
    added, size = pool.add_row(
        auth,
        provider,
        {
            "label": label,
            "auth_type": "api_key",
            "source": "manual",
            "access_token": token,
            "base_url": base_url_for(auth, provider),
        },
    )
    print(f'Added {provider} credential #{size}: "{label}"')
    return added


def _add_login(auth: pool.Auth, args: pool.Args, provider: str, rows: list[pool.PoolRow]) -> pool.PoolRow | None:
    from hermes.cli.commands import _auth_logins
    from hermes.model.credentials.login import LoginFailed

    try:
        return _auth_logins.add_login(auth, args, provider, rows)
    except LoginFailed as failed:
        raise Exit(f"Login failed: {_auth_logins.auth_error_text(auth, failed)}") from failed
