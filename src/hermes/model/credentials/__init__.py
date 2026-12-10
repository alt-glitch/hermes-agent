"""Credentials: the `auth.json` store, the credential pool, OAuth refresh, and the one query the
resolver asks.

- `store`: `auth.json` as users have it on disk (v1), read once into a frozen `AuthSnapshot`;
  every write is one locked re-read, change and atomic replace (`AuthStore.transact`, per-row
  `AuthStore.apply`), so fields this build does not know survive untouched.
- `pool`: the rows of one provider (environment keys and their numbered siblings, `hermes auth
  add` keys, OAuth logins), the selection strategies, cooldowns, and per-row operations (`Mark`,
  `Reset`, `Remove`, `Use`) applied to the store's current row, never a snapshot write-back.
- `oauth`: grants and the single-flight `refresh` (lock, re-read, intent record, POST, one
  commit); each provider is a `RefreshSpec` (data plus one reply reader). Codex is built.
- `query`: `credential_for(store_or_snapshot, provider, endpoint, environ)`, pure, endpoint-bound.
"""
from hermes.model.credentials.oauth import (
    CODEX,
    SPECS,
    Grant,
    GrantRef,
    GrantState,
    NotSent,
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
from hermes.model.credentials.store import AuthSnapshot, AuthStore, PoolRow, RowStatus

__all__ = [
    "CODEX", "SPECS", "AuthSnapshot", "AuthStore", "Binding", "CooldownKind", "Credential", "CredentialKind",
    "Failure", "Grant", "GrantRef", "GrantState", "Mark", "NotSent", "Pool", "PoolRow", "Post", "RefreshError",
    "RefreshSpec", "RefreshUnavailable", "Refused", "Remove", "Reset", "RowStatus", "SignInRequired", "Strategy",
    "TokenReply", "TokenRequest", "Tokens", "Use", "cooldown_until", "credential_for", "grant", "jwt_expiry",
    "refresh", "urllib_post",
]
