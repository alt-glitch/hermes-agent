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

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from hermes_plugin.ids import Seconds
from hermes_plugin.provider import SIGN_IN_TIMEOUT, Credential, KeyCheck, ProviderStatus, SignedOut

from hermes.plugins.runtime.call import Failed

if TYPE_CHECKING:
    from hermes_plugin import ModelProvider

    from hermes.core.home import Home
    from hermes.model import SignInFlow
    from hermes.plugins.runtime.host import Plugins

REFRESH_DEADLINE = 30.0


def accounts(home: Home, environ: Mapping[str, str]) -> tuple[Found, ...]:
    """The profile's enabled plugin providers with a sign-in of their own (the desktop's account cards)."""
    from hermes.plugins.runtime.discover import has_any

    if not has_any(home):
        return ()
    from hermes.plugins.runtime.host import Plugins

    plugins = Plugins.open(home, environ)
    return tuple(Found(plugins, entry.id, declared) for entry, declared in plugins.each_enabled(lambda m: m.providers)
                 if declared.sign_in is not None)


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
    from hermes.plugins.runtime.discover import has_any

    if not provider_id or not has_any(home):
        return None
    from hermes.plugins.runtime.host import Plugins

    plugins = Plugins.open(home, environ)
    for entry, declared in plugins.each_enabled(lambda m: m.providers):
        if provider_id == declared.id or provider_id in declared.names:
            return Found(plugins, entry.id, declared)
    return None


class PluginSignIn:
    """`hermes_plugin.provider.SignIn` for one plugin: the client's sign-in UI and (1.6) the plugin's handle."""

    def __init__(self, ui: Any, plugin: Any) -> None:
        self._ui, self._plugin = ui, plugin

    @property
    def plugin(self) -> Any:
        return self._plugin

    def show(self, text: str) -> None:
        self._ui.show(text)

    def open(self, url: str, code: str = "") -> None:
        self._ui.open(url, code)

    def ask(self, prompt: str, *, secret: bool = False) -> str:
        return self._ui.ask(prompt, secret=secret)

    def redirect(self, authorize: Callable[[str], str], *, callback: str = "/callback", port: int = 0,
                 timeout: Seconds = SIGN_IN_TIMEOUT, label: str = "") -> Mapping[str, str]:
        return self._ui.redirect(authorize, callback=callback, port=port, timeout=timeout, label=label)


def sign_in(found: Found, ui: Any) -> Credential:
    """The credential the plugin's sign-in produced. Raises `SignInError` (no `sign_in`, or it failed: a
    `SystemExit` with words is the plugin telling the person why) or KeyboardInterrupt."""
    if found.declared.sign_in is None:
        raise SignInError(f"{found.declared.label} has no sign-in of its own; set it up as its plugin's README says.")
    handle = found.plugins.activation(found.plugin_id).handle
    answer = found.plugins.call(found.plugin_id, found.declared.sign_in, PluginSignIn(ui, handle))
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
    if found.declared.refresh is None:
        raise SignInError(f"{found.declared.label} cannot refresh a sign-in; sign in again")
    handle = found.plugins.activation(found.plugin_id).handle
    answer = found.plugins.call(found.plugin_id, found.declared.refresh, credential, handle,
                                deadline=REFRESH_DEADLINE)
    if isinstance(answer, Failed) or not isinstance(answer, Credential) or not answer.secret:
        reason = answer.reason if isinstance(answer, Failed) else "no credential returned"
        raise SignInError(f"plugin {found.plugin_id}: refresh failed ({reason})")
    return answer


# A pool row's fields that are Hermes' own: `main`'s `PooledCredential` (agent/credential_pool.py:213-241) and this
# build's bookkeeping. Anything else at the top level of a row is its plugin's: `main`'s plugins stored their own
# fields there (google-ai-ultra: google_sub, email, client_id, granted_scopes, storage_backend, refresh_token).
# `refresh_token` is not counted as Hermes': no plugin row of Hermes' ever used it, a previous plugin's did.
HERMES_ROW_FIELDS = frozenset({
    "id", "label", "auth_type", "priority", "source", "access_token", "last_status", "last_status_at",
    "last_error_code", "last_error_reason", "last_error_message", "last_error_reset_at", "status_cleared_at",
    "base_url", "expires_at", "expires_at_ms", "last_refresh", "inference_base_url", "agent_key",
    "agent_key_expires_at", "request_count", "model_cooldowns", "model_cooldown_kinds", "secret_fingerprint",
    "plugin_extra",
})


def credential_of(row: Mapping[str, Any]) -> Credential | None:
    """A pool row as the plugin stored it (`signin.row_fields`), or as the previous Hermes' plugin did (`main`'s
    `PooledCredential.to_dict`: `expires_at_ms` without `expires_at`, the plugin's own fields at the top level);
    None without a secret."""
    secret = row.get("access_token")
    if not isinstance(secret, str) or not secret:
        return None
    expires, millis = row.get("expires_at"), row.get("expires_at_ms")
    try:
        when = datetime.fromisoformat(expires).timestamp() if isinstance(expires, str) else None
    except ValueError:
        when = None
    if when is None and isinstance(millis, (int, float)) and not isinstance(millis, bool):
        when = millis / 1000
    extra = row.get("plugin_extra")
    own = {key: value for key, value in row.items() if key not in HERMES_ROW_FIELDS and value is not None}
    if isinstance(extra, Mapping):   # an earlier build's rows kept every plugin field there
        own.update(extra)
    return Credential(kind=str(row.get("auth_type") or "oauth"), secret=secret, label=str(row.get("label") or ""),
                      expires_at=when, extra={**own, "source": str(row.get("source") or "")},
                      id=str(row.get("id") or ""))


def credentials(rows: Iterable[Mapping[str, object]]) -> tuple[Credential, ...]:
    """The stored pool rows of a plugin provider as its plugin sees them (with their ids)."""
    return tuple(c for c in (credential_of(row) for row in rows) if c is not None)


def status(found: Found, stored: Sequence[Credential]) -> ProviderStatus | None:
    """The plugin's own account status (`[[provider]] status`), or None when it declares none. Raises
    `SignInError` when it failed."""
    if found.declared.status is None:
        return None
    handle = found.plugins.activation(found.plugin_id).handle
    answer = found.plugins.call(found.plugin_id, found.declared.status, tuple(stored), handle,
                                deadline=REFRESH_DEADLINE)
    if isinstance(answer, Failed) or not isinstance(answer, ProviderStatus):
        reason = answer.reason if isinstance(answer, Failed) else "it returned no status"
        raise SignInError(f"plugin {found.plugin_id}: status failed ({reason})")
    return answer


def sign_out(found: Found, stored: Sequence[Credential], *, revoke: bool, account: str) -> SignedOut | None:
    """The plugin's own sign-out (`[[provider]] sign_out`; *revoke* for `disconnect`), or None when it declares
    none. The caller removes the rows it names. Raises `SignInError` when it failed."""
    if found.declared.sign_out is None:
        return None
    handle = found.plugins.activation(found.plugin_id).handle
    answer = found.plugins.call(found.plugin_id, found.declared.sign_out, tuple(stored), handle,
                                deadline=REFRESH_DEADLINE, keywords={"revoke": revoke, "account": account})
    if isinstance(answer, Failed) or not isinstance(answer, SignedOut):
        reason = answer.reason if isinstance(answer, Failed) else "it returned no answer"
        raise SignInError(f"plugin {found.plugin_id}: sign-out failed ({reason})")
    return answer


def check_key(found: Found, key: str) -> KeyCheck | None:
    """(1.6) The plugin's check of a key the person gave the setup (`[[provider]] check_key`, `main`'s
    `validate_setup_api_key`), or None when it declares none. A check that fails to run lets the key through, as
    `main`'s tier probe proceeds when it cannot tell."""
    if found.declared.check_key is None:
        return None
    handle = found.plugins.activation(found.plugin_id).handle
    answer = found.plugins.call(found.plugin_id, found.declared.check_key, key, handle, deadline=REFRESH_DEADLINE)
    if isinstance(answer, Failed) or not isinstance(answer, KeyCheck):
        reason = answer.reason if isinstance(answer, Failed) else "it returned no answer"
        return KeyCheck(ok=True, lines=(f"  Key check of plugin {found.plugin_id} did not run ({reason}).",))
    return answer


def flow(found: Found) -> SignInFlow:
    """The plugin's sign-in as a model-layer flow, so every client runs it the same way: a terminal with
    `hermes.model.sign_in(..., flow=flow(found))`, the desktop or RPC with `begin_sign_in(..., flow=flow(found))`
    (polled, answered and cancelled like a built-in sign-in). `row_fields` words the row it is stored as."""
    from hermes.model import plugin_flow

    return plugin_flow(lambda ui: row_fields(found, sign_in(found, ui), ""), account=found.declared.account)


def row_fields(found: Found, credential: Credential, label: str) -> dict[str, Any]:
    """The pool row a credential is stored as (`auth.json` v1 `credential_pool.<provider>[]`), in the shape the
    previous Hermes' `PooledCredential` reads (its plugin's own fields at the top level, `expires_at_ms`), so a
    home this build signed in keeps working there. A plugin field named like one of Hermes' own (`priority`,
    `id`, ...) is not stored: it would overwrite Hermes' bookkeeping, as it would in the previous Hermes."""

    fields: dict[str, Any] = {
        "label": label or credential.label or found.declared.id,
        "auth_type": credential.kind or "oauth",
        "source": str(credential.extra.get("source") or f"manual:{found.plugin_id}"),
        "access_token": credential.secret,
    }
    if credential.expires_at is not None:
        fields["expires_at_ms"] = int(credential.expires_at * 1000)
    extra = {k: v for k, v in credential.extra.items() if k != "source"}
    fields.update({k: v for k, v in extra.items() if k not in HERMES_ROW_FIELDS})
    return fields
