"""The Nous account's billing: the overview and the money writes (buy credits, a charge's status, auto-reload, keep
going on credits). Credentials stay out of renderer processes; every call goes through `hermes.model.nous_portal`."""

import uuid
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote

from hermes.core.json import JsonObject
from hermes.model import nous_portal
from hermes.rpc import billing_types as bl
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.BILLING_STATE)(state)
    handlers.add(m.BILLING_CHARGE)(charge)
    handlers.add(m.BILLING_CHARGE_STATUS)(charge_status)
    handlers.add(m.BILLING_AUTO_RELOAD)(auto_reload)
    handlers.add(m.BILLING_KEEP_GOING)(keep_going)
    handlers.add(m.SUBSCRIPTION_PREVIEW)(plan_preview)
    handlers.add(m.SUBSCRIPTION_CHANGE)(plan_change)
    handlers.add(m.SUBSCRIPTION_RESUME)(plan_resume)
    handlers.add(m.SUBSCRIPTION_UPGRADE)(plan_upgrade)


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
    cap = _mapping(billing.get("monthlyCap"))
    current = _mapping(plans.get("current"))
    options = plans.get("tiers")
    tiers = []
    current_id = _text(current.get("tierId"))
    for choice in options if isinstance(options, list) else ():
        choice = _mapping(choice)
        name = _text(choice.get("name"))
        tier_id = _text(choice.get("tierId")) or _text(choice.get("id")) or ""
        # main's findCurrentTier: flagged current, or the id the subscription names.
        is_current = choice.get("isCurrent") is True or bool(tier_id and tier_id == current_id)
        # A retired tier stays listed while it is the current one (a grandfathered plan; main's plans grid).
        if name and (choice.get("isEnabled") is not False or is_current):
            order = choice.get("tierOrder")
            tiers.append(m.BillingTier(name=name, price_usd=_money(choice.get("dollarsPerMonthDisplay")),
                                       monthly_credits=_money(choice.get("monthlyCredits")),
                                       current=is_current, tier_id=tier_id,
                                       tier_order=order if isinstance(order, int) and not isinstance(order, bool)
                                       else 0))
    return m.BillingState(
        status="ready", portal_url=url, organization=_text(org.get("name")), role=_text(org.get("role")),
        balance_usd=_money(billing.get("balanceUsd")),
        monthly_cap_usd=_money(cap.get("limitUsd")), monthly_spent_usd=_money(cap.get("spentThisMonthUsd")),
        monthly_cap_default=bool(cap.get("isDefaultCeiling")),
        auto_refill=_boolean(refill.get("enabled")), refill_threshold_usd=_money(refill.get("thresholdUsd")),
        refill_to_usd=_money(refill.get("reloadToUsd")),
        keep_going=_boolean(_mapping(billing.get("keepGoingOnCredits")).get("enabled")),
        plan=_text(current.get("tierName")) or _text(current.get("name")),
        subscribed=bool(current) if "current" in plans else None, monthly_credits=_money(current.get("monthlyCredits")),
        credits_remaining=_money(current.get("creditsRemaining")), cycle_ends_at=_text(current.get("cycleEndsAt")),
        cancel_at_period_end=_boolean(current.get("cancelAtPeriodEnd")), tiers=tuple(tiers),
        can_change_plan=_can_change_plan(billing, plans, org), team=plans.get("context") == "team",
        pending_tier_name=_text(current.get("pendingDowngradeTierName")) or "",
        pending_at=_text(current.get("pendingDowngradeAt")) or "",
        cancellation_effective_at=_text(current.get("cancellationEffectiveAt")) or "",
        org_id=_text(_mapping(plans.get("org")).get("id")) or _text(org.get("id")) or "")


def _can_change_plan(billing: JsonObject, plans: JsonObject, org: JsonObject) -> bool:
    """main's OrgRoleCapability.can_change_plan: the Portal's canChangePlan when it sends one (the subscription
    read's, else the billing read's), otherwise the legacy OWNER/ADMIN role (of the subscription read when there is
    one: the plans view acts on it)."""
    for answer in (plans, billing):
        if isinstance(said := answer.get("canChangePlan"), bool):
            return said
    role = _mapping(plans.get("org")).get("role") if plans else org.get("role")
    return str(role or "").upper() in ("OWNER", "ADMIN")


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


# --- writes (main's _billing_route rows, tui_gateway/methods_session.py) ------------------------------------------


def _portal(call: Call[Services]) -> nous_portal.Portal | bl.BillingRefusal:
    """The account to bill, or main's not-logged-in refusal (`_billing_not_logged_in`)."""
    home = call.services.home
    portal = nous_portal.connect(home.path, config_files.environ(home))
    if isinstance(portal, nous_portal.Portal):
        return portal
    return _refusal(nous_portal.Refusal("invalid_token", nous_portal.NOT_SIGNED_IN, status=401))


def _refusal(refusal: nous_portal.Refusal) -> bl.BillingRefusal:
    return bl.BillingRefusal(error=refusal.error, message=refusal.message, portal_url=refusal.portal_url,
                             retry_after=refusal.retry_after, actor=refusal.actor, code=refusal.code,
                             recovery=refusal.recovery)


def _amount(raw: str, where: str) -> float:
    """A dollar amount as the JSON number main sends (`float(amount)`); refused when it is not a finite number."""
    if (money := _money(raw.strip())) is None:
        raise Fail("invalid_params", "Enter an amount in dollars.", path=where)
    return float(money)


def _changed(call: Call[Services], method: Literal["PATCH"], route: str, body: JsonObject) -> bl.BillingChanged:
    portal = _portal(call)
    if isinstance(portal, bl.BillingRefusal):
        return bl.BillingChanged(refusal=portal)
    try:
        portal.request(method, route, body)
    except nous_portal.Refused as refused:
        return bl.BillingChanged(refusal=_refusal(refused.refusal))
    return bl.BillingChanged(refusal=None)


def charge(call: Call[Services], params: bl.BuyCredits) -> bl.CreditsCharge:
    """POST /api/billing/charge: 202 {chargeId}, not settled yet. The idempotency key a retry reuses is minted when
    absent and echoed on every answer, so a lost reply is retried as the same charge (main #idempotent routes)."""
    amount = _amount(params.amount_usd, "$.amount_usd")
    key = params.idempotency_key.strip() or str(uuid.uuid4())
    portal = _portal(call)
    if isinstance(portal, bl.BillingRefusal):
        return bl.CreditsCharge(charge_id=None, idempotency_key=key, refusal=portal)
    try:
        answer = portal.request("POST", "/api/billing/charge", {"amountUsd": amount}, idempotency_key=key)
    except nous_portal.Refused as refused:
        return bl.CreditsCharge(charge_id=None, idempotency_key=key, refusal=_refusal(refused.refusal))
    return bl.CreditsCharge(charge_id=_text(answer.get("chargeId")), idempotency_key=key, refusal=None)


def charge_status(call: Call[Services], params: bl.ChargeRef) -> bl.ChargeStatus:
    """GET /api/billing/charge/{id}: one read; the page drives the poll and its five-minute cap."""
    if not params.charge_id.strip():
        raise Fail("invalid_params", "A charge id is required.", path="$.charge_id")
    return bl.ChargeStatus(charge=_charge(call, params))


def _charge(call: Call[Services], ref: bl.ChargeRef) -> bl.ChargeOutcome:
    portal = _portal(call)
    if isinstance(portal, bl.BillingRefusal):
        return portal
    try:
        # A stray slash must not change the path's shape (main quotes with safe="").
        answer = portal.request("GET", f"/api/billing/charge/{quote(ref.charge_id.strip(), safe='')}")
    except nous_portal.Refused as refused:
        return _refusal(refused.refusal)
    match answer.get("status"):
        case "settled":
            return bl.ChargeSettled(amount_usd=_money(answer.get("amountUsd")),
                                    settled_at=_text(answer.get("settledAt")))
        case "failed":
            return bl.ChargeFailed(amount_usd=_money(answer.get("amountUsd")), reason=_text(answer.get("reason")))
        case _:
            return bl.ChargePending()


def auto_reload(call: Call[Services], params: bl.SetAutoReload) -> bl.BillingChanged:
    """PATCH /api/billing/auto-top-up {enabled, threshold, topUpAmount}: main's desktop sends its "reload to" amount
    as topUpAmount."""
    body: JsonObject = {"enabled": params.enabled, "threshold": _amount(params.threshold_usd, "$.threshold_usd"),
                        "topUpAmount": _amount(params.reload_to_usd, "$.reload_to_usd")}
    return _changed(call, "PATCH", "/api/billing/auto-top-up", body)


def keep_going(call: Call[Services], params: bl.SetKeepGoing) -> bl.BillingChanged:
    """PATCH /api/billing/keep-going-on-credits {enabled}: a plan with usage windows keeps going on credits."""
    return _changed(call, "PATCH", "/api/billing/keep-going-on-credits", {"enabled": params.enabled})


# --- the plan (main's subscription.* routes) -----------------------------------------------------------------------


def _tier(raw: str, where: str) -> str:
    if not (tier := raw.strip()):
        raise Fail("invalid_params", "subscription_type_id is required", path=where)
    return tier


_EFFECTS: dict[str, Literal["charge_now", "scheduled", "no_op", "blocked"]] = {
    "charge_now": "charge_now", "scheduled": "scheduled", "no_op": "no_op", "blocked": "blocked"}


def _quote(answer: JsonObject) -> bl.PlanQuote:
    """main's subscription_change_preview_from_payload: an effect this version cannot read is `blocked`."""
    effect = answer.get("effect")
    cents = answer.get("amountDueNowCents")
    return bl.PlanQuote(
        effect=_EFFECTS.get(effect, "blocked") if isinstance(effect, str) else "blocked",
        reason=_text(answer.get("reason")) or "", current_tier_id=_text(answer.get("currentTierId")) or "",
        current_tier_name=_text(answer.get("currentTierName")) or "",
        target_tier_id=_text(answer.get("targetTierId")) or "",
        target_tier_name=_text(answer.get("targetTierName")) or "",
        monthly_credits_delta=_money(answer.get("monthlyCreditsDelta")),
        amount_due_now_cents=int(cents) if isinstance(cents, int | float) and not isinstance(cents, bool) else None,
        effective_at=_text(answer.get("effectiveAt")) or "")


def plan_preview(call: Call[Services], params: bl.PlanRef) -> bl.PlanPreview:
    """POST /api/billing/subscription/preview: a chargeless quote (it still needs billing:manage: it shows amounts)."""
    tier = _tier(params.subscription_type_id, "$.subscription_type_id")
    portal = _portal(call)
    if isinstance(portal, bl.BillingRefusal):
        return bl.PlanPreview(preview=portal)
    try:
        answer = portal.request("POST", "/api/billing/subscription/preview", {"subscriptionTypeId": tier})
    except nous_portal.Refused as refused:
        return bl.PlanPreview(preview=_refusal(refused.refusal))
    return bl.PlanPreview(preview=_quote(answer))


def _pending(call: Call[Services], method: Literal["PUT", "DELETE"], body: JsonObject | None) -> bl.PlanChanged:
    portal = _portal(call)
    if isinstance(portal, bl.BillingRefusal):
        return bl.PlanChanged(message="", refusal=portal)
    try:
        answer = portal.request(method, "/api/billing/subscription/pending-change", body)
    except nous_portal.Refused as refused:
        return bl.PlanChanged(message="", refusal=_refusal(refused.refusal))
    return bl.PlanChanged(message=_text(answer.get("message")) or "", refusal=None)


def plan_change(call: Call[Services], params: bl.ChangePlan) -> bl.PlanChanged:
    """PUT /api/billing/subscription/pending-change: the one end-of-period intent (main: a cancellation, or a
    tier change; an upgrade is refused there by the Portal because it charges now)."""
    if params.cancel:
        return _pending(call, "PUT", {"type": "cancellation"})
    if not params.subscription_type_id.strip():
        raise Fail("invalid_params", "subscription_type_id or cancel is required", path="$.subscription_type_id")
    return _pending(call, "PUT", {"type": "tier_change", "subscriptionTypeId": params.subscription_type_id.strip()})


def plan_resume(call: Call[Services], _params: m.Empty) -> bl.PlanChanged:
    """DELETE /api/billing/subscription/pending-change: chargeless, but it turns recurring spend back on."""
    return _pending(call, "DELETE", None)


def plan_upgrade(call: Call[Services], params: bl.UpgradePlan) -> bl.PlanUpgrade:
    """POST /api/billing/subscription/upgrade: the one money route (prorate, charge, switch the plan); idempotent
    like a charge. A card check or a decline answers its status with the Portal's recovery page."""
    tier = _tier(params.subscription_type_id, "$.subscription_type_id")
    key = params.idempotency_key.strip() or str(uuid.uuid4())
    portal = _portal(call)
    if isinstance(portal, bl.BillingRefusal):
        return bl.PlanUpgrade(idempotency_key=key, upgrade=portal)
    try:
        answer = portal.request("POST", "/api/billing/subscription/upgrade", {"subscriptionTypeId": tier},
                                idempotency_key=key)
    except nous_portal.Refused as refused:
        return bl.PlanUpgrade(idempotency_key=key, upgrade=_refusal(refused.refusal))
    return bl.PlanUpgrade(idempotency_key=key, upgrade=bl.Upgraded(
        status=_text(answer.get("status")) or "", target_tier_name=_text(answer.get("targetTierName")) or "",
        recovery_url=_text(answer.get("recoveryUrl")) or "", reason=_text(answer.get("reason")) or ""))
