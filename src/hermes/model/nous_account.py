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
from hermes.model.credentials import AuthStore
from hermes.model.credentials.login import nous
from hermes.model.credentials.oauth import jwt_claims
from hermes.model.credentials.singletons import is_guest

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
    def parse(cls, value: object) -> ToolAccess | None:
        if not isinstance(value, Mapping):
            return None
        coverage = value.get("coverage")
        covered = {k: v is True for k, v in coverage.items() if isinstance(k, str)} if isinstance(
            coverage, Mapping) else {}
        return cls(value.get("enabled") is True, covered)


@dataclass(frozen=True, slots=True)
class Account:
    logged_in: bool
    source: Source
    portal_url: str | None = None
    paid_access: bool | None = None
    tool_access: ToolAccess | None = None
    tier: str | None = None
    managed_tools: bool | None = None
    error: str | None = None

    @property
    def anonymous(self) -> bool:
        """The free tier: no Nous account behind the login (the claim is wire data: compared normalized)."""
        return (self.tier or "").strip().lower() == _ANONYMOUS

    @property
    def tool_gateway_entitled(self) -> bool:
        """Paid access, or a live free tool pool (`entitled_for` narrows it per category)."""
        return self.paid_access is True or bool(self.tool_access and self.tool_access.enabled)

    def entitled_for(self, category: str) -> bool:
        pool = self.tool_access
        return self.paid_access is True or bool(pool and pool.enabled and pool.coverage.get(category) is True)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _flag(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _portal(state: Mapping[str, object], environ: Mapping[str, str]) -> str | None:
    """`main`'s `_portal_base_url`: the environment's override, else the login's own Portal, else None."""
    value = (environ.get("HERMES_PORTAL_BASE_URL") or environ.get("NOUS_PORTAL_BASE_URL")
             or state.get("portal_base_url"))
    return value.strip().rstrip("/") if isinstance(value, str) and value.strip() else None


def _from_claims(token: str, state: Mapping[str, object], portal: str | None, now: float) -> Account | None:
    claims = jwt_claims(token)
    exp = claims.get("exp")
    if not claims or isinstance(exp, bool) or not isinstance(exp, int | float) or exp <= now + _MIN_TTL:
        return None
    return Account(True, Source.JWT, portal, _flag(claims.get("paid_access")),
                   ToolAccess.parse(claims.get("tool_access")),
                   _text(claims.get("account_tier")) or _text(state.get("account_tier")),
                   _flag(claims.get("managed_tools")))


def _from_payload(payload: JsonObject, state: Mapping[str, object], portal: str | None) -> Account:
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
                                                          else None) or tier,
                   _flag(payload.get("managed_tools")))


def held_token(state: Mapping[str, object]) -> str:
    """The token a managed-tools call sends (`main`'s `held_connectors_token`): the login's, else a guest's
    connectors-only one. A guest without the free tier is no account login here (`guest_without_free_tier`)."""
    if is_guest(state) and state.get("welcome_claim") is not True:
        return ""
    slots = (state, state.get("connectors_token") if is_guest(state) else None)
    return next((str(s["access_token"]) for s in slots
                 if isinstance(s, Mapping) and isinstance(s.get("access_token"), str) and s["access_token"]), "")


def _fetched(token: str, portal: str | None, environ: Mapping[str, str]) -> JsonObject:
    """`main`'s `_fetch_nous_account_info` for a pool row's token, sent as it is (a pool row is not refreshed here)."""
    with httpx.Client(timeout=8.0, verify=tls.context(environ)) as client:
        response = client.get(f"{portal or nous.PORTAL}{ACCOUNT_ROUTE}",
                              headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    response.raise_for_status()
    payload = response.json()
    return payload if isinstance(payload, dict) else {}


def _from_pool(store: AuthStore, portal: str | None, environ: Mapping[str, str], now: float) -> Account:
    rows = store.read().rows("nous")
    oauth = [r for r in rows if r.raw.get("access_token") and (r.is_oauth or r.refresh_token)]
    if oauth:
        row = oauth[0]
        token = str(row.raw["access_token"])
        own = _text(row.raw.get("portal_base_url")) or portal
        local = _from_claims(token, row.raw, own, now)
        if local is not None:
            return local
        try:
            return _from_payload(_fetched(token, own, environ), row.raw, own)
        except (httpx.HTTPError, OSError, ValueError) as error:
            return Account(True, Source.ERROR, own, error=str(error) or type(error).__name__)
    if any(r.secret for r in rows):
        return Account(False, Source.INFERENCE_KEY, portal, error="portal_oauth_missing")
    return Account(False, Source.NONE, portal)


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


__all__ = ["ACCOUNT_ROUTE", "COVERAGE", "Account", "Source", "ToolAccess", "account", "held_token"]
