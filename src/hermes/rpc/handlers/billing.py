"""Read-only Nous account overview. Credentials and checkout stay out of renderer processes."""

from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING
from urllib.parse import quote

from hermes.core.json import JsonObject
from hermes.model import nous_portal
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
    portal = nous_portal.connect(home.path, config_files.environ(home))
    match portal:
        case "unreadable":
            raise Fail("conflict", "Cannot read auth.json. Restore it before checking billing.")
        case "signed_out" | "guest" | "unavailable":
            return m.BillingState(status=portal)
    try:
        billing = portal.request("GET", "/api/billing/state")
        if not billing:
            return m.BillingState(status="unavailable")
        try:
            plans = portal.request("GET", "/api/billing/subscription")
        except nous_portal.Refused:
            plans = {}
        if _mapping(plans.get("org")).get("id") != _mapping(billing.get("org")).get("id"):
            plans = {}
        return _overview(portal.url, billing, plans)
    except nous_portal.Refused as refused:
        expired = refused.refusal.status == 401 and not refused.refusal.retryable  # the credential was refused
        return m.BillingState(status="expired" if expired else "unavailable")
