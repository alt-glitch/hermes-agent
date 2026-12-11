"""Sign-in and refresh for plugin model providers (API 1.1): the plugin owns the flow, Hermes keeps the credential.

`provider(home, environ, provider_id)` finds the enabled plugin declaring a provider (manifests only).
`sign_in(found, ui)` runs its `sign_in(ui) -> Credential` through the plugin call boundary (no deadline: a person
is answering); the caller stores the answer as a pool row of the provider in the profile's `auth.json`, beside
every other provider's keys and logins, so `hermes auth list/remove/reset/priority` work on it unchanged and the
previous Hermes reads the same rows. `refreshed(found, credential)` runs its `refresh(credential, plugin)` when a
stored credential is near its `expires_at`; the caller writes the answer back under the store's lock.

A plugin never reads or writes `auth.json`: it sees only the credential of its own provider that a request or a
refresh hands it.
"""

from __future__ import annotations

import contextlib
import getpass
import sys
import webbrowser
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes_plugin import ModelProvider
    from hermes_plugin.provider import Credential

    from hermes.core.home import Home
    from hermes.model import SignInFlow
    from hermes.plugins._host import Plugins

REFRESH_DEADLINE = 30.0


class SignInError(Exception):
    """The plugin's sign-in or refresh failed; the message is for the person."""


@dataclass(frozen=True, slots=True)
class Found:
    """An enabled plugin's provider."""

    plugins: Plugins
    plugin_id: str
    declared: ModelProvider


def provider(home: Home, environ: Mapping[str, str], provider_id: str) -> Found | None:
    """The enabled plugin of the profile that declares *provider_id*, or None."""
    from hermes.plugins._discover import has_any

    if not provider_id or not has_any(home):
        return None
    from hermes.plugins._host import Plugins

    plugins = Plugins.open(home, environ)
    for entry, declared in plugins.each_enabled(lambda m: m.providers):
        if declared.id == provider_id:
            return Found(plugins, entry.id, declared)
    return None


class TerminalSignIn:
    """`hermes_plugin.provider.SignIn` on a terminal."""

    def show(self, text: str) -> None:
        print(text)

    def open(self, url: str, code: str = "") -> None:
        print(f"Open this address to sign in: {url}")
        if code:
            print(f"Then enter this code: {code}")
        with contextlib.suppress(webbrowser.Error):
            webbrowser.open(url)

    def ask(self, prompt: str, *, secret: bool = False) -> str:
        if secret and sys.stdin.isatty():
            return getpass.getpass(prompt)
        try:
            return input(prompt)
        except EOFError:
            raise KeyboardInterrupt from None


def sign_in(found: Found, ui: Any) -> Credential:
    """The credential the plugin's sign-in produced. Raises `SignInError` (no `sign_in`, or it failed: a
    `SystemExit` with words is the plugin telling the person why) or KeyboardInterrupt."""
    from hermes_plugin.provider import Credential

    from hermes.plugins._call import Failed

    if found.declared.sign_in is None:
        raise SignInError(f"{found.declared.label} has no sign-in of its own; set it up as its plugin's README says.")
    answer = found.plugins.call(found.plugin_id, found.declared.sign_in, ui)
    if isinstance(answer, Failed):
        error = answer.error
        if isinstance(error, KeyboardInterrupt):
            raise error
        reason = str(error.code) if isinstance(error, SystemExit) and isinstance(error.code, str) else answer.reason
        raise SignInError(reason)
    if not isinstance(answer, Credential) or not answer.secret:
        raise SignInError(f"plugin {found.plugin_id}: its sign-in returned no credential")
    return answer


def refreshed(found: Found, credential: Credential) -> Credential:
    """The plugin's fresh credential for *credential*. Raises `SignInError` when it has no `refresh` or it failed
    (the stored one is then left as it is: the next request finds it expired and the person signs in again)."""
    from hermes_plugin.provider import Credential

    from hermes.plugins._call import Failed

    if found.declared.refresh is None:
        raise SignInError(f"{found.declared.label} cannot refresh a sign-in; sign in again")
    handle = found.plugins.activation(found.plugin_id).handle
    answer = found.plugins.call(found.plugin_id, found.declared.refresh, credential, handle,
                                deadline=REFRESH_DEADLINE)
    if isinstance(answer, Failed) or not isinstance(answer, Credential) or not answer.secret:
        reason = answer.reason if isinstance(answer, Failed) else "no credential returned"
        raise SignInError(f"plugin {found.plugin_id}: refresh failed ({reason})")
    return answer


def flow(found: Found) -> SignInFlow:
    """The plugin's sign-in as a model-layer flow, so every client runs it the same way: a terminal with
    `hermes.model.sign_in(..., flow=flow(found))`, the desktop or RPC with `begin_sign_in(..., flow=flow(found))`
    (polled, answered and cancelled like a built-in sign-in). `row_fields` words the row it is stored as."""
    from hermes.model import plugin_flow

    return plugin_flow(lambda ui: row_fields(found, sign_in(found, ui), ""))


def row_fields(found: Found, credential: Credential, label: str) -> dict[str, Any]:
    """The pool row a credential is stored as (`auth.json` v1 `credential_pool.<provider>[]`)."""
    from datetime import UTC, datetime

    fields: dict[str, Any] = {
        "label": label or credential.label or found.declared.id,
        "auth_type": credential.kind or "oauth",
        "source": str(credential.extra.get("source") or f"manual:{found.plugin_id}"),
        "access_token": credential.secret,
    }
    if credential.expires_at is not None:
        fields["expires_at"] = datetime.fromtimestamp(credential.expires_at, UTC).isoformat()
    extra = {k: v for k, v in credential.extra.items() if k != "source"}
    if extra:
        fields["plugin_extra"] = extra
    return fields
