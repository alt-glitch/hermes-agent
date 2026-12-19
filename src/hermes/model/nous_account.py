"""What the profile's Nous account is entitled to (`main`'s hermes_cli/nous_account.py `get_nous_portal_account_info`).

`account()` reads the stored Nous login: an access token that outlives the next minute is read locally (its claims
carry `paid_access` and the free tool pool's `tool_access`; the server stays the authority, this is for showing
state); otherwise `GET <portal>/api/oauth/account` answers, through `nous_portal` (which refreshes a due login and
retries once on a 401). With no login, a Nous pool row answers instead: an OAuth row as the login would, an
inference key as "credentials present, entitlement unknown". A failed lookup is an `Account` whose source is
`ERROR`, never an exception: every reader shows state, none must fail because the Portal is down.
"""

import enum
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from hermes.core import tls
from hermes.core.json import JsonObject
from hermes.model import nous_portal
from hermes.model.credentials import AuthStore, Pool, PoolRow
from hermes.model.credentials.login import nous
from hermes.model.credentials.oauth import jwt_claims
from hermes.model.credentials.singletons import is_guest
from hermes.model.credentials.store import epoch

# The free tool pool's categories, as the Portal mints them into `tool_access.coverage` (`main`'s
# TOOL_COVERAGE_CATEGORIES); `fal-video` is never funded by the pool.
COVERAGE = ("firecrawl", "fal", "fal-video", "openai-audio", "browser-use", "modal")
ACCOUNT_ROUTE = "/api/oauth/account"
_MIN_TTL = 60   # a token about to expire is not read locally: the Portal is asked (`main` min_jwt_ttl_seconds)
_ANONYMOUS = "anonymous"


class Source(enum.StrEnum):
    JWT = "jwt"
    ACCOUNT_API = "account_api"
    INFERENCE_KEY = "inference_key"
    NONE = "none"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ToolAccess:
    """The free tool pool (Portal `tool_access`): live or not, and which categories it funds. Only a literal
    JSON `true` counts, for `enabled` and for each category."""

    enabled: bool = False
    coverage: Mapping[str, bool] = field(default_factory=dict)

    @classmethod
    def parse(cls, value: object) -> ToolAccess:
        """A non-object is no pool (`main` fails closed)."""
        if not isinstance(value, Mapping):
            return cls()
        coverage = value.get("coverage")
        covered = {k: v is True for k, v in coverage.items() if isinstance(k, str)} if isinstance(
            coverage, Mapping) else {}
        return cls(value.get("enabled") is True, covered)


_NO_POOL = ToolAccess()


@dataclass(frozen=True, slots=True)
class Account:
    """*paid_access* None: the Portal did not say (an older token, a failed lookup). "" for a text it did not give."""

    logged_in: bool
    source: Source
    portal_url: str = ""
    paid_access: bool | None = None
    tool_access: ToolAccess = _NO_POOL
    tier: str = ""
    error: str = ""

    @property
    def anonymous(self) -> bool:
        """The free tier: no Nous account behind the login (the claim is wire data: compared normalized)."""
        return self.tier.strip().lower() == _ANONYMOUS

    @property
    def tool_gateway_entitled(self) -> bool:
        """Paid access, or a live free tool pool (`entitled_for` narrows it per category)."""
        return self.paid_access is True or self.tool_access.enabled

    def entitled_for(self, category: str) -> bool:
        pool = self.tool_access
        return self.paid_access is True or (pool.enabled and pool.coverage.get(category) is True)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _flag(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _portal(state: Mapping[str, object], environ: Mapping[str, str]) -> str:
    """`main`'s `_portal_base_url`: the environment's override, else the login's own Portal, else ""."""
    value = (environ.get("HERMES_PORTAL_BASE_URL") or environ.get("NOUS_PORTAL_BASE_URL")
             or state.get("portal_base_url"))
    return value.strip().rstrip("/") if isinstance(value, str) else ""


def _from_claims(token: str, state: Mapping[str, object], portal: str, now: float) -> Account | None:
    claims = jwt_claims(token)
    exp = claims.get("exp")
    if not claims or isinstance(exp, bool) or not isinstance(exp, int | float) or exp <= now + _MIN_TTL:
        return None
    return Account(True, Source.JWT, portal, _flag(claims.get("paid_access")),
                   ToolAccess.parse(claims.get("tool_access")),
                   _text(claims.get("account_tier")) or _text(state.get("account_tier")))


def _from_payload(payload: JsonObject, state: Mapping[str, object], portal: str) -> Account:
    tier = _text(state.get("account_tier"))
    if not payload:
        return Account(True, Source.ERROR, portal, tier=tier, error="empty_account_response")
    if isinstance(payload.get("error"), str):
        return Account(True, Source.ERROR, portal, tier=tier, error=str(payload["error"]) or "account_response_error")
    access = payload.get("paid_service_access")
    paid = None
    if isinstance(access, Mapping):
        paid = _flag(access.get("allowed"))
        paid = paid if paid is not None else _flag(access.get("paid_access"))
    user = payload.get("user")
    return Account(True, Source.ACCOUNT_API, portal, paid, ToolAccess.parse(payload.get("tool_access")),
                   _text(payload.get("account_tier")) or (_text(user.get("account_tier")) if isinstance(user, Mapping)
                                                          else "") or tier)


def held_token(state: Mapping[str, object]) -> str:
    """The token a managed-tools call sends (`main`'s `held_connectors_token`): the login's, else a guest's
    connectors-only one. A guest without the free tier is no account login here (`guest_without_free_tier`)."""
    if is_guest(state) and state.get("welcome_claim") is not True:
        return ""
    slots = (state, state.get("connectors_token") if is_guest(state) else None)
    return next((str(s["access_token"]) for s in slots
                 if isinstance(s, Mapping) and isinstance(s.get("access_token"), str) and s["access_token"]), "")


def _fetched(token: str, portal: str, environ: Mapping[str, str]) -> JsonObject:
    """`main`'s `_fetch_nous_account_info` for a pool row's token, sent as it is (a pool row is not refreshed here)."""
    with httpx.Client(timeout=8.0, verify=tls.context(environ)) as client:
        response = client.get(f"{portal or nous.PORTAL}{ACCOUNT_ROUTE}",
                              headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    response.raise_for_status()
    payload = response.json()
    return payload if isinstance(payload, dict) else {}


def pool_login(store: AuthStore, environ: Mapping[str, str]) -> PoolRow | None:
    """The Nous pool row `main` reads when no login is stored (`_select_nous_pool_entry`): the one whose agent key,
    then access token, expires last, then the lowest priority; None for an empty pool."""
    rows = [r for r in Pool(store, "nous", environ).rows if r.secret or r.raw.get("access_token")]
    return max(rows, default=None, key=lambda r: (
        epoch(r.raw.get("agent_key_expires_at")) or 0.0, epoch(r.raw.get("expires_at")) or 0.0, -r.priority))


def portal_oauth(row: PoolRow) -> bool:
    """A Portal OAuth row (an access token from a sign-in), not a pasted inference key."""
    return bool(row.raw.get("access_token")) and (row.auth_type.lower().startswith("oauth") or bool(row.refresh_token))


def _from_pool(store: AuthStore, portal: str, environ: Mapping[str, str], now: float) -> Account:
    row = pool_login(store, environ)
    if row is None:
        return Account(False, Source.NONE, portal)
    if not portal_oauth(row):
        return Account(False, Source.INFERENCE_KEY, portal, error="portal_oauth_missing")
    token = str(row.raw["access_token"])
    own = _text(row.raw.get("portal_base_url")) or portal
    local = _from_claims(token, row.raw, own, now)
    if local is not None:
        return local
    try:
        return _from_payload(_fetched(token, own, environ), row.raw, own)
    except (httpx.HTTPError, OSError, ValueError) as error:
        return Account(True, Source.ERROR, own, error=str(error) or type(error).__name__)


def account(home: Path, environ: Mapping[str, str], *, now: float | None = None) -> Account:
    """The profile's Nous entitlement, read as `main` reads it (never raises)."""
    store = AuthStore.at(home)
    state = store.read().provider_state("nous") or {}
    portal = _portal(state, environ)
    token = held_token(state)
    clock = time.time() if now is None else now
    if not token:
        return _from_pool(store, portal, environ, clock)
    local = _from_claims(token, state, portal, clock)
    if local is not None:
        return local
    connected = nous_portal.connect(home, environ)
    if isinstance(connected, str):
        return Account(bool(state.get("access_token")), Source.ERROR, portal, tier=_text(state.get("account_tier")),
                       error=connected)
    try:
        payload = connected.request("GET", ACCOUNT_ROUTE)
    except nous_portal.Refused as refused:
        return Account(True, Source.ERROR, portal, tier=_text(state.get("account_tier")),
                       error=refused.refusal.message)
    return _from_payload(payload, state, portal)


__all__ = ["ACCOUNT_ROUTE", "COVERAGE", "Account", "Source", "ToolAccess", "account", "held_token", "pool_login",
           "portal_oauth"]
