"""Read-only Nous account overview. Credentials and checkout stay out of renderer processes."""

from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote, urlparse

import httpx

from hermes.core import tls
from hermes.core.home import account_home
from hermes.core.json import JsonObject
from hermes.model.credentials import AuthStore, GrantRef, Places, RefreshUnavailable, SignInRequired, refresh
from hermes.model.credentials.login import nous
from hermes.model.credentials.singletons import is_guest
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.BILLING_STATE)(state)


def _money(raw: object) -> str | None:
    if not isinstance(raw, str | int | float) or isinstance(raw, bool):
        return None
    try:
        value = Decimal(str(raw))
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value.adjusted()) > 30:
        return None
    return format(value, "f")


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _mapping(value: object) -> JsonObject:
    return value if isinstance(value, dict) else {}


def _boolean(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _overview(portal: str, billing: JsonObject, plans: JsonObject) -> m.BillingState:
    org = _mapping(billing.get("org"))
    slug = _text(org.get("slug"))
    if slug in (".", ".."):
        slug = None
    url = f"{portal}/orgs/{quote(slug, safe='')}/billing" if slug else f"{portal}/billing"
    refill = _mapping(billing.get("autoReload"))
    current = _mapping(plans.get("current"))
    options = plans.get("tiers")
    tiers = []
    for choice in options if isinstance(options, list) else ():
        choice = _mapping(choice)
        name = _text(choice.get("name"))
        if name and choice.get("isEnabled") is not False:
            tiers.append(m.BillingTier(name=name, price_usd=_money(choice.get("dollarsPerMonthDisplay")),
                                       monthly_credits=_money(choice.get("monthlyCredits")),
                                       current=choice.get("isCurrent") is True))
    return m.BillingState(
        status="ready", portal_url=url, organization=_text(org.get("name")), role=_text(org.get("role")),
        balance_usd=_money(billing.get("balanceUsd")),
        monthly_cap_usd=_money(_mapping(billing.get("monthlyCap")).get("limitUsd")),
        auto_refill=_boolean(refill.get("enabled")), refill_threshold_usd=_money(refill.get("thresholdUsd")),
        refill_to_usd=_money(refill.get("reloadToUsd")), keep_going=_boolean(billing.get("keepGoingOnCredits")),
        plan=_text(current.get("tierName")) or _text(current.get("name")),
        subscribed=bool(current) if "current" in plans else None, monthly_credits=_money(current.get("monthlyCredits")),
        credits_remaining=_money(current.get("creditsRemaining")), cycle_ends_at=_text(current.get("cycleEndsAt")),
        cancel_at_period_end=_boolean(current.get("cancelAtPeriodEnd")), tiers=tuple(tiers))


def state(call: Call[Services], _params: m.Empty) -> m.BillingState:
    home = call.services.home
    store = AuthStore.at(home.path)
    snapshot = store.read()
    if snapshot.corrupt:
        raise Fail("conflict", "Cannot read auth.json. Restore it before checking billing.")
    login = snapshot.provider_state("nous")
    if not login or not (login.get("access_token") or login.get("refresh_token")):
        return m.BillingState(status="signed_out")
    if is_guest(login):
        return m.BillingState(status="guest")
    env = config_files.environ(home)
    places = Places(home.path, account_home(env), env)
    portal = nous.portal_of(login, {})
    if login.get("portal_base_url") and str(login["portal_base_url"]).rstrip("/") != portal:
        return m.BillingState(status="unavailable")
    target = urlparse(portal)
    if target.username or target.password or target.query or target.fragment:
        return m.BillingState(status="unavailable")
    ref = GrantRef("nous")
    # Account reads use the portal grant's lifetime, independent of its inference entitlement.
    spec = replace(nous.SPEC, expires=None, expiry="expires_at")

    def check_account(token: str) -> None:
        current = store.read().provider_state("nous")
        if (not current or current.get("access_token") != token or is_guest(current)
                or nous.portal_of(current, {}) != portal):
            raise ValueError("The signed-in account changed.")
    try:
        token = refresh(store, ref, places=places, spec=spec).access_token
        with httpx.Client(timeout=15, verify=tls.context(env)) as client:
            def get(path: Literal["state", "subscription"]) -> JsonObject:
                nonlocal token
                url = f"{portal}/api/billing/{path}"
                check_account(token)
                response = client.get(url, headers={"Authorization": f"Bearer {token}"})
                if response.status_code == 401:
                    if not login.get("refresh_token"):
                        raise SignInRequired(ref, "expired", "Sign in to Nous again.")
                    token = refresh(store, ref, failed_access_token=token, places=places, spec=spec).access_token
                    check_account(token)
                    response = client.get(url, headers={"Authorization": f"Bearer {token}"})
                return _mapping(response.raise_for_status().json())

            billing = get("state")
            if not billing:
                return m.BillingState(status="unavailable")
            try:
                plans = get("subscription")
            except (httpx.HTTPError, ValueError):
                plans = {}
            if _mapping(plans.get("org")).get("id") != _mapping(billing.get("org")).get("id"):
                plans = {}
            check_account(token)
            return _overview(portal, billing, plans)
    except SignInRequired:
        return m.BillingState(status="expired")
    except (OSError, ValueError, httpx.HTTPError, RefreshUnavailable):
        return m.BillingState(status="unavailable")
