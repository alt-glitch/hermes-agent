"""What `hermes status`, `hermes doctor` and the model pickers show: the route the next turn takes,
which providers have a credential, whether a turn would send it, and the models each offers.

It resolves exactly as a turn does (the `model` section through `RouteRequest.from_section`, the
store read once, `resolve(..., auth=snapshot)`, `credential_for` per provider), and it only reads:
no lock, no seeding, no refresh, no write (READ-SURFACE-DIVERGENCE). A login whose token is due
says so (`REFRESH_DUE`); the next turn refreshes it, never this view.
"""

import enum
import functools
import time
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from hermes.core.endpoint import Endpoint
from hermes.model.credentials import (
    SPECS,
    AuthSnapshot,
    AuthStore,
    Binding,
    GrantRef,
    GrantState,
    RowStatus,
    cooldown_until,
    credential_for,
    grant,
)
from hermes.model.credentials.pool import model_reset
from hermes.model.provider_table import Catalog, Provider, catalog
from hermes.model.routing import RouteError, RouteRequest, resolve
from hermes.model.types import Route


class CredentialState(enum.StrEnum):
    READY = "ready"                    # a turn would send it as it is
    REFRESH_DUE = "refresh_due"        # an OAuth login the next turn refreshes before sending
    COOLING = "cooling"                # every key it has is benched until `until`
    SIGN_IN_AGAIN = "sign_in_again"    # the login is spent or revoked
    MISSING = "missing"                # nothing set or stored for it


@dataclass(frozen=True, slots=True)
class ProviderView:
    id: str
    label: str
    state: CredentialState
    source: str                        # `env:<VAR>`, `pool:<row id>`, `providers.<id>`, or ""
    endpoint: str                      # where its requests go ("" when the endpoint is computed per request)
    models: tuple[str, ...]            # what its picker offers when its own list is not fetched
    until: float | None = None         # COOLING: when the first key is usable again

    @property
    def configured(self) -> bool:
        return self.state is not CredentialState.MISSING

    @property
    def usable(self) -> bool:
        return self.state in (CredentialState.READY, CredentialState.REFRESH_DUE)


@dataclass(frozen=True, slots=True)
class Inventory:
    route: Route | None                # the next turn's route; None when it does not resolve
    problem: str                       # why it does not ("" when it does)
    providers: tuple[ProviderView, ...]

    def get(self, provider: str) -> ProviderView | None:
        return next((view for view in self.providers if view.id == provider), None)

    @property
    def configured(self) -> tuple[ProviderView, ...]:
        return tuple(view for view in self.providers if view.configured)

    @property
    def picker(self) -> tuple[ProviderView, ...]:
        """The providers a model picker lists, in `main`'s order and membership (`catalog.toml` [picker])."""
        order = _picker()[0]
        by_id = {view.id: view for view in self.providers}
        return tuple(by_id[slug] for slug in order if slug in by_id)


@functools.cache
def _models() -> Mapping[str, tuple[str, ...]]:
    data = tomllib.loads(resources.files("hermes.model").joinpath("catalog.toml").read_text(encoding="utf-8"))
    return {provider: tuple(ids) for provider, ids in data["models"].items()}


@functools.cache
def _picker() -> tuple[tuple[str, ...], Mapping[str, str]]:
    data = tomllib.loads(resources.files("hermes.model").joinpath("catalog.toml").read_text(encoding="utf-8"))
    return tuple(data["picker"]["order"]), dict(data["picker"].get("labels", {}))


def models(provider: str) -> tuple[str, ...]:
    """The models *provider*'s picker offers without asking it (`main`'s static catalog)."""
    return _models().get(provider, ())


def inventory(home: str | Path, config: Mapping[str, object], environ: Mapping[str, str], *,
              request: RouteRequest | None = None, now: float | None = None, table: Catalog | None = None
              ) -> Inventory:
    """The view for *home* under the merged *config*. *request*: the turn's own request when the
    caller has overrides (`--model`, `--provider`); else the `model` section's. *table*: the provider
    table a session of the profile resolves against (its plugins' providers added), else the shipped one."""
    snapshot = AuthStore.at(home).read()
    now = time.time() if now is None else now
    route, problem = None, ""
    try:
        route = resolve(request or turn_request(config), environ, auth=snapshot, table=table)
    except RouteError as error:
        problem = str(error)
    views = tuple(_view(row, snapshot, environ, now, route.model if route and route.provider == row.id else "")
                  for row in (table or catalog()).providers.values())
    return Inventory(route, problem, views)


def borrowed(config: Mapping[str, object], environ: Mapping[str, str]) -> tuple[str, ...]:
    """External logins and SDK configuration visible to a read-only listing.

    Discovery never grants permission to select a route, refresh a token or bill a cloud account.
    In particular an ambient Google credential path can appear here without opting into Vertex.
    """
    from hermes.core import paths
    from hermes.model.credentials.seed import Sources, read_file_json
    from hermes.model.credentials.singletons import claude_code_login, qwen_path

    account = paths.user_home(environ)
    from hermes.model.credentials.oauth import system_keychain

    sources = Sources(environ, config, None, Path(account) if account else None, system_keychain())
    found = []
    if claude_code_login(sources) is not None:
        found.append("anthropic")
    qwen = qwen_path(sources)
    data = read_file_json(qwen) if qwen else None
    if data and str(data.get("access_token") or "").strip():
        found.append("qwen-oauth")

    # Asking the SDK for credentials can run a credential process or probe a metadata server.
    def configured(key: str) -> bool:
        return bool(environ.get(key, "").strip())

    if (configured("AWS_ACCESS_KEY_ID") and configured("AWS_SECRET_ACCESS_KEY")) or any(
        configured(key) for key in ("AWS_BEARER_TOKEN_BEDROCK", "AWS_PROFILE", "AWS_WEB_IDENTITY_TOKEN_FILE",
                                   "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "AWS_CONTAINER_CREDENTIALS_FULL_URI")
    ):
        found.append("bedrock")
    vertex = config.get("vertex")
    project = vertex.get("project_id") if isinstance(vertex, Mapping) else None
    if configured("VERTEX_PROJECT_ID") or str(project or "").strip() or any(
        configured(key) and Path(environ[key]).is_file()
        for key in ("VERTEX_CREDENTIALS_PATH", "GOOGLE_APPLICATION_CREDENTIALS")
    ):
        found.append("vertex")
    return tuple(found)


def turn_request(config: Mapping[str, object]) -> RouteRequest:
    """The request a turn makes of the `model` section (a bare string is the model)."""
    section: Any = config.get("model")
    section = dict(section) if isinstance(section, Mapping) else {"default": section}
    agent = config.get("agent")
    return RouteRequest.from_section(section, dict(agent) if isinstance(agent, Mapping) else {}, config=config)


def _endpoint(row: Provider, environ: Mapping[str, str]) -> Endpoint | None:
    url = (environ.get(row.base_url_env, "").strip() if row.base_url_env else "") or row.base_url
    try:
        return Endpoint.parse(url) if url else None
    except ValueError:
        return None


def _view(row: Provider, snapshot: AuthSnapshot, environ: Mapping[str, str], now: float, model: str) -> ProviderView:
    endpoint = _endpoint(row, environ)

    def view(state: CredentialState, source: str = "", until: float | None = None) -> ProviderView:
        label = _picker()[1].get(row.id) or row.display or row.id
        return ProviderView(row.id, label, state, source, endpoint.url if endpoint else "",
                            models(row.id), until)

    if endpoint is not None and (found := credential_for(snapshot, row.id, endpoint, environ, now=now, model=model)):
        return view(CredentialState.REFRESH_DUE if found.refresh_due else CredentialState.READY, found.source)
    if endpoint is None and (key := next((k for k in row.keys if environ.get(k, "").strip()), None)):
        return view(CredentialState.READY, f"env:{key}")
    binding = Binding.of(row, environ)
    rows = [r for r in snapshot.rows(row.id) if endpoint is None or not r.base_url or binding.allows(endpoint)]
    benched = [max(cooldown_until(r, sole=len(rows) == 1) or 0, model_reset(r, now, model) or 0)
               for r in rows if r.status is not RowStatus.DEAD]
    benched = [until for until in benched if until > now]
    if benched:
        return view(CredentialState.COOLING, until=min(benched))
    held = grant(snapshot, GrantRef(row.id)) if row.id in SPECS else None
    dead = any(r.status is RowStatus.DEAD for r in rows)
    if dead or (held is not None and held.state(now, SPECS[row.id].skew) is GrantState.SIGN_IN_AGAIN):
        return view(CredentialState.SIGN_IN_AGAIN)
    return view(CredentialState.MISSING)
