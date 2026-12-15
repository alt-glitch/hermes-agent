"""The signed-in Nous account's billing writes, for the desktop's Billing page (`main`'s `billing.charge`,
`billing.charge_status`, `billing.auto_reload`, `billing.keep_going_on_credits`, tui_gateway/methods_session.py).

A refusal by the Portal is an answer, not an RPC error: `refusal` carries `main`'s typed outcome so the page can
offer the right next step (`insufficient_scope`: ask for Remote Spending; `rate_limited`: wait `retry_after`
seconds; a business denial: the Portal's own page at `portal_url`). Money is a decimal string.
"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class BillingRefusal:
    """`error`: insufficient_scope, remote_spending_revoked, session_revoked, rate_limited, stripe_unavailable,
    upgrade_cap_exceeded, network_error, endpoint_unavailable, invalid_token, or the Portal's own code (for example
    cli_billing_disabled, role_required, no_payment_method, monthly_cap_exceeded). `actor` (self|admin), `code` and
    `recovery` (reconnect|login|enable_account_toggle) are the Remote-Spending contract's extras."""

    kind: Literal["refused"] = "refused"
    error: str
    message: str
    portal_url: str
    """The Portal's page for this refusal (absolute); "" when it names none."""
    retry_after: int | None
    actor: str
    code: str
    recovery: str


@dataclass(frozen=True, slots=True, kw_only=True)
class BuyCredits:
    amount_usd: str
    idempotency_key: str = ""
    """Reuse the key a refused or lost attempt answered so a retry is the same charge; empty mints one."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CreditsCharge:
    """The charge was accepted (`charge_id`, not yet settled: poll `billing.charge_status`), or `refusal` says why
    not. `idempotency_key` is echoed either way."""

    charge_id: str | None
    idempotency_key: str
    refusal: BillingRefusal | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ChargeRef:
    charge_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ChargePending:
    """Not settled yet. An unknown id reads pending too (the Portal never says 404); the caller decides when a pending
    charge has taken too long."""

    kind: Literal["pending"] = "pending"


@dataclass(frozen=True, slots=True, kw_only=True)
class ChargeSettled:
    kind: Literal["settled"] = "settled"
    amount_usd: str | None
    settled_at: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class ChargeFailed:
    kind: Literal["failed"] = "failed"
    amount_usd: str | None
    reason: str | None


type ChargeOutcome = ChargePending | ChargeSettled | ChargeFailed | BillingRefusal


@dataclass(frozen=True, slots=True, kw_only=True)
class ChargeStatus:
    """One read of a charge, or why the Portal would not answer it."""

    charge: ChargeOutcome


@dataclass(frozen=True, slots=True, kw_only=True)
class SetAutoReload:
    enabled: bool
    threshold_usd: str
    reload_to_usd: str


@dataclass(frozen=True, slots=True, kw_only=True)
class SetKeepGoing:
    enabled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class BillingChanged:
    """Saved (`refusal` None), or why the Portal would not."""

    refusal: BillingRefusal | None


# --- the plan (main's subscription.preview / change / resume / upgrade) ------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanRef:
    subscription_type_id: str
    """The tier's stable id from the plan catalogue (never its name)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanQuote:
    """What choosing a tier would do, charging nothing (main's SubscriptionChangePreview). `effect`: charge_now (an
    upgrade, `amount_due_now_cents` prorated), scheduled (a downgrade or same-price change at `effective_at`), no_op
    (already on it), blocked (`reason` says why; also any answer this version cannot read: never charge on a
    malformed quote)."""

    kind: Literal["quote"] = "quote"
    effect: Literal["charge_now", "scheduled", "no_op", "blocked"]
    reason: str
    current_tier_id: str
    current_tier_name: str
    target_tier_id: str
    target_tier_name: str
    monthly_credits_delta: str | None
    amount_due_now_cents: int | None
    effective_at: str


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanPreview:
    preview: PlanQuote | BillingRefusal


@dataclass(frozen=True, slots=True, kw_only=True)
class ChangePlan:
    """Schedule the single end-of-period change: a lower or same-price tier, or (`cancel`) a cancellation. An
    upgrade charges now and goes through `subscription.upgrade`."""

    subscription_type_id: str = ""
    cancel: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanChanged:
    """Scheduled or cleared (`message` is the Portal's sentence, "" when it sent none), or why not."""

    message: str
    refusal: BillingRefusal | None


@dataclass(frozen=True, slots=True, kw_only=True)
class UpgradePlan:
    subscription_type_id: str
    idempotency_key: str = ""
    """Reuse the key a refused or lost attempt answered so a retry is the same charge; empty mints one."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Upgraded:
    """The Portal's answer to the paid upgrade. `status` is its own (for example upgraded, requires_action,
    payment_failed); `recovery_url` finishes a card check or a declined payment on the Portal."""

    kind: Literal["upgraded"] = "upgraded"
    status: str
    target_tier_name: str
    recovery_url: str
    reason: str


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanUpgrade:
    idempotency_key: str
    upgrade: Upgraded | BillingRefusal
