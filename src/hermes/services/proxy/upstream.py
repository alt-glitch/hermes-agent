"""The providers `hermes proxy` forwards to, and the credential each request carries (`main`'s
`hermes_cli/proxy/adapters`).

An upstream answers three questions: is a login there at all (`ready`, no network, so `proxy start`
can refuse before it binds a port), which bearer and base URL the next request carries (`bearer`,
refreshing a due login under the store's lock as the model layer does), and which other bearer to
try once after the upstream refused the first (`retry`: Nous refreshes the login it was refused
with; xAI refreshes on 401 and moves to the next pool row on 401 or 429). Every method blocks
(store locks, token refreshes): the server calls them off its event loop.
"""

import abc
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermes.core.endpoint import Endpoint
from hermes.core.home import account_home
from hermes.core.secret import Secret
from hermes.core.units import epoch_seconds
from hermes.model import catalog
from hermes.model.credentials import (
    AuthStore,
    Credential,
    Failure,
    GrantRef,
    Places,
    Pool,
    RefreshError,
    query,
    refresh,
    seed,
)
from hermes.model.credentials.login import nous, xai
from hermes.model.credentials.singletons import is_guest


class Unready(Exception):
    """No bearer can be had: the message says why and what to run (the proxy answers 401 with it)."""


@dataclass(frozen=True, slots=True)
class Bearer:
    token: Secret
    base_url: str                                   # e.g. https://inference-api.nousresearch.com/v1
    expires_at: str | None = None                   # informational, for `proxy status`
    headers: tuple[tuple[str, str], ...] = field(default=())   # the upstream's own, added when absent


@dataclass(frozen=True, slots=True)
class Profile:
    """Where an upstream reads its login: the profile home, its environment (`.env` over the
    process's) and its effective config."""

    home: Path
    environ: Mapping[str, str]
    config: Mapping[str, object]

    @property
    def store(self) -> AuthStore:
        return AuthStore.at(self.home)

    @property
    def places(self) -> Places:
        return Places(self.home, account_home(self.environ), dict(self.environ))


class Upstream(abc.ABC):
    name: str
    display: str
    sign_in: str
    paths: frozenset[str]                           # under the proxy's /v1; anything else is a 404

    def __init__(self, profile: Profile) -> None:
        self.profile = profile
        # Requests share one upstream: a refresh or a rotation runs once at a time.
        self._lock = threading.Lock()

    @abc.abstractmethod
    def ready(self) -> bool: ...

    @abc.abstractmethod
    def bearer(self) -> Bearer: ...

    def retry(self, failed: Bearer, status: int) -> Bearer | None:
        return None

    def _seed_pool(self, provider: str) -> None:
        """The provider's pool as `main`'s `load_pool` leaves it: each login's mirror row seeded."""
        profile = self.profile
        seed.load(profile.store, provider, seed.Sources(profile.environ, profile.config, profile.home,
                                                        account_home(profile.environ)))


class NousUpstream(Upstream):
    """The Nous Portal login: its access token is the inference JWT."""

    name, display, sign_in = "nous", "Nous Portal", "hermes auth add nous"
    paths = frozenset({"/chat/completions", "/completions", "/embeddings", "/models"})

    def _state(self) -> Mapping[str, object] | None:
        # The profile's own login, else the root's it borrows (`main` 4acad5db4f).
        return self.profile.store.read().provider_state("nous")

    def ready(self) -> bool:
        state = self._state() or {}
        return bool(state.get("agent_key") or (state.get("refresh_token") and state.get("access_token")))

    def bearer(self) -> Bearer:
        return self._bearer(force=False, failed="")

    def retry(self, failed: Bearer, status: int) -> Bearer | None:
        if status != 401:
            return None
        # A peer that already replaced the refused token wins; otherwise the refresh is spent now.
        return self._bearer(force=True, failed=failed.token.reveal())

    def _bearer(self, *, force: bool, failed: str) -> Bearer:
        with self._lock:
            state = self._state()
            if state is None or is_guest(state):
                raise Unready("Not logged into Nous Portal. Run `hermes auth add nous` first.")
            store = self.profile.store
            held = state.get("access_token")
            try:
                grant = refresh(store, GrantRef("nous"), force=force, failed_access_token=failed,
                                places=self.profile.places, reason="runtime_access_refresh_failure")
            except RefreshError as error:
                # A refused refresh is recorded by `refresh` inside the store's own transaction;
                # nothing is written back here (`main` 49ef0e9772).
                raise Unready(f"Failed to refresh Nous Portal credentials: {error.detail}") from error
            if grant.access_token != held:
                # A refresh happened: the pool's mirror row follows the login (`main`'s
                # `_sync_nous_pool_from_auth_store` after a persisted refresh).
                self._seed_pool("nous")
            now = epoch_seconds(time.time())
            settled = store.read().provider_state("nous") or {}
            if not grant.access_token or nous.invoke_problem(grant.access_token, settled, now):
                raise Unready("Nous Portal refresh did not return a usable inference JWT. "
                              "Try `hermes auth add nous` to re-authenticate.")
            # The environment's override is a runtime destination (dev/staging) and wins; else the
            # Portal-named URL if it is a Nous host; else production.
            override = self.profile.environ.get("NOUS_INFERENCE_BASE_URL", "").strip().rstrip("/")
            base = override or nous.inference_url(settled.get("inference_base_url"), self.profile.environ) \
                or nous.INFERENCE
            expires = settled.get("agent_key_expires_at") or settled.get("expires_at")
            return Bearer(Secret(grant.access_token), base.rstrip("/"),
                          expires if isinstance(expires, str) else None)


class XaiUpstream(Upstream):
    """xAI Grok through the `xai-oauth` pool (SuperGrok / Premium+ logins)."""

    name, display, sign_in = "xai", "xAI Grok OAuth", "hermes auth add xai-oauth --type oauth"
    paths = frozenset({"/responses", "/chat/completions", "/completions", "/embeddings", "/models"})
    provider = "xai-oauth"

    def __init__(self, profile: Profile) -> None:
        super().__init__(profile)
        self._held: tuple[Pool, Credential] | None = None

    def _endpoint(self) -> Endpoint:
        row = catalog().providers[self.provider]
        configured = self.profile.environ.get(row.base_url_env, "").strip() if row.base_url_env else ""
        return Endpoint.parse(configured or row.base_url)

    def _pool(self) -> Pool:
        self._seed_pool(self.provider)
        return Pool(self.profile.store, self.provider, self.profile.environ)

    def ready(self) -> bool:
        return bool(self._pool().available())

    def bearer(self) -> Bearer:
        with self._lock:
            pool = self._pool()
            if not pool.rows:
                raise Unready("No xAI OAuth credentials found. Run `hermes auth add xai-oauth --type oauth` first.")
            return self._take(pool, exclude=None)

    def retry(self, failed: Bearer, status: int) -> Bearer | None:
        if status not in (401, 429):
            return None
        with self._lock:
            if self._held is None:
                return None
            pool, credential = self._held
            # 401: the login may only need a refresh (when it has a refresh token to spend). 429: never
            # refresh; bench the key and move on.
            row = next((r for r in pool.rows if r.id == credential.row_id), None)
            if status == 401 and credential.grant is not None and row is not None and row.refresh_token:
                try:
                    renewed = refresh(self.profile.store, credential.grant, force=True,
                                      failed_access_token=failed.token.reveal(), places=self.profile.places)
                except RefreshError:
                    renewed = None
                if renewed is not None and renewed.access_token != failed.token.reveal():
                    return self._bearer_of(credential.row_id, Secret(renewed.access_token), pool)
            if credential.row_id is not None:
                pool.mark(credential.row_id, Failure(status))
            try:
                fresh = self._take(pool, exclude=failed.token)
            except Unready:
                return None
            return None if fresh.token == failed.token else fresh

    def _take(self, pool: Pool, exclude: Secret | None) -> Bearer:
        # `main` takes the pool's next row whatever its base URL and sends its key there: the row's own
        # origin, the one its key was issued for.
        rows = [r for r in pool.available() if r.secret != exclude]
        endpoint = Endpoint.parse(rows[0].base_url) if rows and rows[0].base_url else self._endpoint()
        found = query.reserve(pool, endpoint, "", exclude=exclude) if rows else None
        if found is None:
            raise Unready("No available xAI OAuth credentials found. Run `hermes auth reset xai-oauth` or "
                          "re-authenticate with `hermes auth add xai-oauth --type oauth`.")
        _row, credential = found
        secret = credential.secret
        if credential.refresh_due and credential.grant is not None:
            try:
                secret = Secret(refresh(self.profile.store, credential.grant, places=self.profile.places).access_token)
            except RefreshError as error:
                raise Unready(f"Failed to refresh xAI OAuth credentials: {error}") from error
        self._held = (pool, credential)
        return self._bearer_of(credential.row_id, secret, pool)

    def _bearer_of(self, row_id: object, secret: Secret, pool: Pool) -> Bearer:
        if not secret.reveal().strip():
            raise Unready("xAI OAuth credential pool entry did not contain an access token. "
                          "Re-authenticate with `hermes auth add xai-oauth --type oauth`.")
        pool.reload()
        row = next((r for r in pool.rows if r.id == row_id), None)
        base = ((row.base_url if row else "") or str(self._endpoint())).strip().rstrip("/")
        expires = row.raw.get("expires_at") if row else None
        version = _configured_version(self.profile.config)
        return Bearer(secret, base, expires if isinstance(expires, str) else None,
                      tuple(xai.grok_build_headers(base, version).items()))


def _configured_version(config: Mapping[str, object]) -> str:
    """`x-grok-client-version` from `model.extra_headers` / `model.default_headers`, if set."""
    model = config.get("model")
    for key in ("extra_headers", "default_headers"):
        headers = model.get(key) if isinstance(model, Mapping) else None
        if isinstance(headers, Mapping):
            for name, value in headers.items():
                if str(name).lower() == "x-grok-client-version" and value is not None and str(value).strip():
                    return str(value).strip()
    return ""


UPSTREAMS: Mapping[str, type[Upstream]] = {"nous": NousUpstream, "xai": XaiUpstream}


def upstream(name: str, profile: Profile) -> Upstream:
    """The upstream for `--provider NAME`; raises ValueError naming the ones there are."""
    key = (name or "").strip().lower()
    if key not in UPSTREAMS:
        raise ValueError(f"Unknown proxy upstream provider: {name!r}. Available: {', '.join(sorted(UPSTREAMS))}")
    return UPSTREAMS[key](profile)
