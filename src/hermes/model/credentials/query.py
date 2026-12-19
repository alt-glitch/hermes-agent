"""`credential_for`: which key a request to one endpoint carries. Pure over a store snapshot.

The answer is the first of: a usable pool row (in priority order: `hermes auth add` keys, seeded
environment keys, OAuth logins), the provider's own OAuth login when no row mirrors it, then an
environment key not yet in the pool. A key only ever goes to the origin it was issued for
(CRED-ENDPOINT-BINDING): a row to its `base_url` (or its provider's endpoint), an environment key to
its provider's endpoint, the override in the provider's `base_url_env`, or a host the provider names.
Nothing here refreshes: an OAuth credential whose token is due says so (`refresh_due`), and the
caller runs `oauth.refresh` and asks again (READ-SURFACE-DIVERGENCE: a read never writes).
"""

import dataclasses
import enum
import time
from collections.abc import Mapping
from dataclasses import dataclass

from hermes.core.endpoint import Endpoint
from hermes.model.credentials.oauth import GrantRef, GrantState, Places, read_file, read_grant, site_of, specs
from hermes.model.credentials.pool import Binding, Pool, env_names, hydrate, usable
from hermes.model.credentials.store import AuthSnapshot, AuthStore, PoolRow, RowId
from hermes.model.provider_table import Catalog, Provider, catalog
from hermes.model.types import Secret


class CredentialKind(enum.StrEnum):
    ENV = "env"        # an environment variable not (yet) in the pool
    POOL = "pool"      # a pool row (manual, seeded from the environment, or an OAuth login's row)
    OAUTH = "oauth"    # the provider's own OAuth login
    WELCOME = "welcome"  # a short-lived inference key for the welcome host only


@dataclass(frozen=True, slots=True)
class Credential:
    kind: CredentialKind
    provider: str
    secret: Secret
    origin: tuple[str, str, int]       # the origin this key may be sent to: the endpoint asked about
    source: str                        # `env:<VAR>`, `pool:<row id>`, `providers.<id>`
    row_id: RowId | None = None
    grant: GrantRef | None = None      # the OAuth grant behind the secret, for `oauth.refresh`
    refresh_due: bool = False          # refresh the grant before sending (the secret may be stale or blank)


def _lender_places(snapshot: AuthSnapshot, provider: str, row_id: RowId | None, places: Places | None) -> Places | None:
    """A grant a profile borrows keeps its files in the root's home (`.anthropic_oauth.json`)."""
    if places is None or snapshot.lender is None or not snapshot.borrows(provider, row_id):
        return places
    return dataclasses.replace(places, home=snapshot.lender)


def _grant_state(snapshot: AuthSnapshot, ref: GrantRef, now: float, places: Places | None) -> GrantState | None:
    spec = specs().get(ref.provider)
    places = _lender_places(snapshot, ref.provider, ref.row_id, places)
    held = read_grant(snapshot.data, ref, spec, places) if spec else None
    return held.state(now, spec.margin(held.access_token)) if held and spec else None


def _file_secret(snapshot: AuthSnapshot, row: PoolRow, places: Places | None) -> PoolRow:
    """A row standing for another program's login carries no secret on disk: read it from the file."""
    spec = specs().get(row.provider)
    places = _lender_places(snapshot, row.provider, row.id, places)
    site = site_of(spec, row.raw, GrantRef(row.provider, row.id)) if spec and places and not row.secret else None
    data = (site.other.load(places) if site.other else read_file(site.locate(places))) if site and places else None
    return row.with_secret(Secret(site.read(data)[0])) if site and data is not None else row


def _from_row(snapshot: AuthSnapshot, row: PoolRow, endpoint: Endpoint, now: float,
              places: Places | None) -> Credential | None:
    grant = None
    spec = specs().get(row.provider)
    # A row seeded from the environment (an `sk-ant-oat` token is an oauth row, as main types it) carries the
    # variable's value: no stored grant stands behind it, so none is looked up (or renewed) for it.
    if row.is_oauth and spec is not None and not row.source.startswith("env:"):
        grant = GrantRef(row.provider, None if row.source == spec.mirror else row.id)
    state = _grant_state(snapshot, grant, now, places) if grant else None
    if state in (GrantState.SIGN_IN_AGAIN, GrantState.ABSENT):
        return None
    return Credential(CredentialKind.POOL, row.provider, row.secret, endpoint.origin, f"pool:{row.id}",
                      row.id, grant, refresh_due=state not in (None, GrantState.LIVE))


def reserve(pool: Pool, endpoint: Endpoint, model: str, *, exclude: Secret | None = None
            ) -> tuple[PoolRow, Credential] | None:
    """Select an eligible grant at dispatch using the same checks as the read-only query."""
    def credential(snapshot: AuthSnapshot, row: PoolRow) -> Credential | None:
        return _from_row(snapshot, row, endpoint, pool.clock(), None)

    return pool.reserve(endpoint, model, credential, exclude=exclude)


def credential_for(source: AuthStore | AuthSnapshot, provider_id: str, endpoint: Endpoint,
                   environ: Mapping[str, str], *, now: float | None = None, model: str = "",
                   table: Catalog | None = None, places: Places | None = None) -> Credential | None:
    """The credential a request from *provider_id* (a provider id, or a `custom:<name>` pool) to
    *endpoint* carries, or None when nothing stored or set may be sent there. *places*: where
    other programs' logins live, for rows that stand for one (none are read without it)."""
    snapshot = source.read() if isinstance(source, AuthStore) else source
    now = time.time() if now is None else now
    row: Provider | None = (table or catalog()).providers.get(provider_id)
    binding = Binding.of(row, environ) if row else Binding()
    rows = tuple(_file_secret(snapshot, hydrate(r, snapshot, environ), places) for r in snapshot.rows(provider_id))
    for candidate in usable(rows, endpoint, binding, now, model):
        if found := _from_row(snapshot, candidate, endpoint, now, places):
            return found
    if row is None or not binding.allows(endpoint):
        return None
    spec = specs().get(provider_id)
    mirrored = spec is not None and any(r.source == spec.mirror for r in rows)
    guest = provider_id == "nous" and (snapshot.provider_state("nous") or {}).get("auth_method") == "anonymous"
    owner_route = not snapshot.borrows(provider_id) or Binding.of(row, {}).allows(endpoint)
    if spec is not None and not mirrored and not guest and owner_route:
        ref = GrantRef(provider_id)
        state = _grant_state(snapshot, ref, now, places)
        if state in (GrantState.LIVE, GrantState.DUE, GrantState.INTERRUPTED):
            held = read_grant(snapshot.data, ref, spec)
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
