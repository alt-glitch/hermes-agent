"""`credential_for`: which key a request to one endpoint carries. Pure over a store snapshot.

The answer is the first of: a usable pool row (in priority order: `hermes auth add` keys, seeded
environment keys, OAuth logins), the provider's own OAuth login when no row mirrors it, then an
environment key not yet in the pool. A key only ever goes to the origin it was issued for
(CRED-ENDPOINT-BINDING): a row to its `base_url` (or its provider's endpoint), an environment key to
its provider's endpoint, the override in the provider's `base_url_env`, or a host the provider names.
Nothing here refreshes: an OAuth credential whose token is due says so (`refresh_due`), and the
caller runs `oauth.refresh` and asks again (READ-SURFACE-DIVERGENCE: a read never writes).
"""
from __future__ import annotations

import enum
import time
from collections.abc import Mapping
from dataclasses import dataclass

from hermes.core.endpoint import Endpoint
from hermes.model._catalog import Catalog, Provider, catalog
from hermes.model.credentials.oauth import SPECS, GrantRef, GrantState, read_grant
from hermes.model.credentials.pool import Binding, env_names, hydrate, usable
from hermes.model.credentials.store import AuthSnapshot, AuthStore, PoolRow
from hermes.model.types import Secret


class CredentialKind(enum.StrEnum):
    ENV = "env"        # an environment variable not (yet) in the pool
    POOL = "pool"      # a pool row (manual, seeded from the environment, or an OAuth login's row)
    OAUTH = "oauth"    # the provider's own OAuth login


@dataclass(frozen=True, slots=True)
class Credential:
    kind: CredentialKind
    provider: str
    secret: Secret
    origin: tuple[str, str, int]       # the origin this key may be sent to: the endpoint asked about
    source: str                        # `env:<VAR>`, `pool:<row id>`, `providers.<id>`
    row_id: str | None = None
    grant: GrantRef | None = None      # the OAuth grant behind the secret, for `oauth.refresh`
    refresh_due: bool = False          # refresh the grant before sending (the secret may be stale or blank)


def _grant_state(snapshot: AuthSnapshot, ref: GrantRef, now: float) -> GrantState | None:
    spec = SPECS.get(ref.provider)
    held = read_grant(snapshot.data, ref, spec) if spec else None
    return held.state(now, spec.skew) if held and spec else None


def _from_row(snapshot: AuthSnapshot, row: PoolRow, endpoint: Endpoint, now: float) -> Credential | None:
    grant = None
    if row.is_oauth and row.provider in SPECS:
        grant = GrantRef(row.provider, None if row.source == "device_code" else row.id)
    state = _grant_state(snapshot, grant, now) if grant else None
    if state in (GrantState.SIGN_IN_AGAIN, GrantState.ABSENT):
        return None
    return Credential(CredentialKind.POOL, row.provider, Secret(row.secret), endpoint.origin, f"pool:{row.id}",
                      row.id, grant, refresh_due=state not in (None, GrantState.LIVE))


def credential_for(source: AuthStore | AuthSnapshot, provider_id: str, endpoint: Endpoint,
                   environ: Mapping[str, str], *, now: float | None = None,
                   table: Catalog | None = None) -> Credential | None:
    """The credential a request from *provider_id* (a provider id, or a `custom:<name>` pool) to
    *endpoint* carries, or None when nothing stored or set may be sent there."""
    snapshot = source.read() if isinstance(source, AuthStore) else source
    now = time.time() if now is None else now
    row: Provider | None = (table or catalog()).providers.get(provider_id)
    binding = Binding.of(row, environ) if row else Binding()
    rows = tuple(hydrate(r, snapshot, environ) for r in snapshot.rows(provider_id))
    for candidate in usable(rows, endpoint, binding, now):
        if found := _from_row(snapshot, candidate, endpoint, now):
            return found
    if row is None or not binding.allows(endpoint):
        return None
    mirrored = any(r.source == "device_code" for r in rows)
    if provider_id in SPECS and not mirrored:
        ref = GrantRef(provider_id)
        state = _grant_state(snapshot, ref, now)
        if state in (GrantState.LIVE, GrantState.DUE, GrantState.INTERRUPTED):
            held = read_grant(snapshot.data, ref, SPECS[provider_id])
            secret = held.access_token if held else ""
            return Credential(CredentialKind.OAUTH, provider_id, Secret(secret), endpoint.origin,
                              f"providers.{provider_id}", None, ref, refresh_due=state is not GrantState.LIVE)
    # A key the pool holds keeps its bench; a key the user removed stays removed.
    pooled = {r.source for r in rows} | snapshot.suppressed(provider_id)
    for name in env_names(row.keys, environ):
        value = environ.get(name, "").strip()
        if value and f"env:{name}" not in pooled:
            return Credential(CredentialKind.ENV, provider_id, Secret(value), endpoint.origin, f"env:{name}")
    return None
