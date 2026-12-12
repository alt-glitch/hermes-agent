"""Credentials: the `auth.json` store, the credential pool, OAuth refresh, and the one query the
resolver asks.

- `store`: `auth.json` as users have it on disk (v1), read once into a frozen `AuthSnapshot`;
  every write is one locked re-read, change and atomic replace (`AuthStore.transact`, per-row
  `AuthStore.apply`), so fields this build does not know survive untouched.
- `lending`: a named profile's store borrows the root's: per provider, the root's login and pool
  when the profile has none, and where each write to a borrowed sign-in lands (`AuthStore.at` builds
  it; a refresh of a borrowed grant runs on the root's store).
- `pool`: the rows of one provider (environment keys and their numbered siblings, `hermes auth
  add` keys, OAuth logins), the selection strategies, cooldowns, and per-row operations (`Mark`,
  `Reset`, `Remove`, `Use`) applied to the store's current row, never a snapshot write-back.
- `oauth`: grants and the single-flight `refresh` (lock, re-read, intent record, POST, one
  commit); each provider is a `RefreshSpec` (data plus one reply reader).
- `specs`: every provider's `RefreshSpec` (Codex, Nous, Anthropic, xAI, Qwen, MiniMax).
- `login`: the sign-in flows, one module per provider.
- `connectors`: profile-scoped Nous access for hosted app connectors.
- `seed`, `singletons`, `providers`: a pool as `hermes auth` shows it (rows brought in line with
  their sources), the logins that seed rows, and the providers `hermes auth` knows.
- `query`: `credential_for(store_or_snapshot, provider, endpoint, environ)`, pure, endpoint-bound.
- `signin`: sign-in as functions (`sign_in`, `begin` -> `Attempt`), stored as `main` stores a login.

The root loads a name's module when the name is first used, so a resolve never loads the sign-in flows.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.model.credentials.lending import Lent
    from hermes.model.credentials.oauth import (
        FileSite,
        Grant,
        GrantRef,
        GrantState,
        NotSent,
        Places,
        Post,
        RefreshError,
        RefreshSpec,
        RefreshUnavailable,
        Refused,
        SignInRequired,
        TokenReply,
        TokenRequest,
        Tokens,
        grant,
        jwt_expiry,
        label_from_token,
        refresh,
        urllib_post,
    )
    from hermes.model.credentials.pool import (
        Binding,
        CooldownKind,
        Failure,
        Mark,
        Pool,
        Remove,
        Reset,
        Strategy,
        Use,
        cooldown_until,
    )
    from hermes.model.credentials.query import Credential, CredentialKind, credential_for
    from hermes.model.credentials.specs import CODEX, SPECS
    from hermes.model.credentials.store import AuthSnapshot, AuthStore, PoolRow, RowStatus

_WHERE = {
    "CODEX": "hermes.model.credentials.specs",
    "SPECS": "hermes.model.credentials.specs",
    "AuthSnapshot": "hermes.model.credentials.store",
    "AuthStore": "hermes.model.credentials.store",
    "Binding": "hermes.model.credentials.pool",
    "CooldownKind": "hermes.model.credentials.pool",
    "Credential": "hermes.model.credentials.query",
    "CredentialKind": "hermes.model.credentials.query",
    "Failure": "hermes.model.credentials.pool",
    "FileSite": "hermes.model.credentials.oauth",
    "Grant": "hermes.model.credentials.oauth",
    "GrantRef": "hermes.model.credentials.oauth",
    "GrantState": "hermes.model.credentials.oauth",
    "Lent": "hermes.model.credentials.lending",
    "Mark": "hermes.model.credentials.pool",
    "NotSent": "hermes.model.credentials.oauth",
    "Places": "hermes.model.credentials.oauth",
    "Pool": "hermes.model.credentials.pool",
    "PoolRow": "hermes.model.credentials.store",
    "Post": "hermes.model.credentials.oauth",
    "RefreshError": "hermes.model.credentials.oauth",
    "RefreshSpec": "hermes.model.credentials.oauth",
    "RefreshUnavailable": "hermes.model.credentials.oauth",
    "Refused": "hermes.model.credentials.oauth",
    "Remove": "hermes.model.credentials.pool",
    "Reset": "hermes.model.credentials.pool",
    "RowStatus": "hermes.model.credentials.store",
    "SignInRequired": "hermes.model.credentials.oauth",
    "Strategy": "hermes.model.credentials.pool",
    "TokenReply": "hermes.model.credentials.oauth",
    "TokenRequest": "hermes.model.credentials.oauth",
    "Tokens": "hermes.model.credentials.oauth",
    "Use": "hermes.model.credentials.pool",
    "cooldown_until": "hermes.model.credentials.pool",
    "credential_for": "hermes.model.credentials.query",
    "grant": "hermes.model.credentials.oauth",
    "jwt_expiry": "hermes.model.credentials.oauth",
    "label_from_token": "hermes.model.credentials.oauth",
    "refresh": "hermes.model.credentials.oauth",
    "urllib_post": "hermes.model.credentials.oauth",
}

__all__ = [
    "CODEX",
    "SPECS",
    "AuthSnapshot",
    "AuthStore",
    "Binding",
    "CooldownKind",
    "Credential",
    "CredentialKind",
    "Failure",
    "FileSite",
    "Grant",
    "GrantRef",
    "GrantState",
    "Lent",
    "Mark",
    "NotSent",
    "Places",
    "Pool",
    "PoolRow",
    "Post",
    "RefreshError",
    "RefreshSpec",
    "RefreshUnavailable",
    "Refused",
    "Remove",
    "Reset",
    "RowStatus",
    "SignInRequired",
    "Strategy",
    "TokenReply",
    "TokenRequest",
    "Tokens",
    "Use",
    "cooldown_until",
    "credential_for",
    "grant",
    "jwt_expiry",
    "label_from_token",
    "refresh",
    "urllib_post",
]


def __getattr__(name: str) -> object:
    module = _WHERE.get(name)
    if module is None:
        raise AttributeError(f"module 'hermes.model.credentials' has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(module), name)
    globals()[name] = value
    return value

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "connectors",
    "keychain",
    "lending",
    "login",
    "oauth",
    "pool",
    "providers",
    "query",
    "seed",
    "signin",
    "singletons",
    "specs",
    "store",
    "welcome",
]
