"""The desktop's billing writes through the wire against a local Portal stand-in (never the real one: these routes
charge a card). What reaches the Portal (method, path, JSON body, Idempotency-Key) and how each refusal reads are
`main`'s (hermes_cli/nous_billing.py, tui_gateway/billing_view._serialize_billing_error)."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.nous_portal_standin import Answer, PortalStandIn, signed_in
from tests.integration.test_rpc_settings import Client


@pytest.fixture
def portal() -> Iterator[PortalStandIn]:
    stand_in = PortalStandIn()
    try:
        yield stand_in
    finally:
        stand_in.close()


@pytest.fixture
def backend(tmp_path: Path, portal: PortalStandIn) -> Iterator[Client]:
    (tmp_path / "auth.json").write_text(json.dumps(signed_in(portal.url)))
    client = Client(tmp_path)
    try:
        yield client
    finally:
        client.close()


def test_a_charge_sends_a_json_number_and_one_idempotency_key_a_retry_reuses(
        backend: Client, portal: PortalStandIn) -> None:
    first = backend.ok("billing.charge", {"amount_usd": "25.50"})
    assert first["charge_id"] == "ch_1" and first["refusal"] is None and first["idempotency_key"]
    sent = portal.seen[-1]
    assert (sent.method, sent.path, sent.body) == ("POST", "/api/billing/charge", {"amountUsd": 25.5})
    assert sent.idempotency_key == first["idempotency_key"] and sent.bearer == "fictional-portal-token"
    again = backend.ok("billing.charge", {"amount_usd": "25.50", "idempotency_key": first["idempotency_key"]})
    assert again["idempotency_key"] == first["idempotency_key"] == portal.seen[-1].idempotency_key
    assert backend.fails("billing.charge", {"amount_usd": "lots"}) == "invalid_params"
    assert len(portal.seen) == 2  # a refused amount never reaches the Portal


def test_refusals_read_as_mains_typed_outcomes(backend: Client, portal: PortalStandIn) -> None:
    def refused(answer: Answer) -> dict:
        portal.scripted[("POST", "/api/billing/charge")] = answer
        reply = backend.ok("billing.charge", {"amount_usd": "10"})
        assert reply["charge_id"] is None and reply["idempotency_key"] == portal.seen[-1].idempotency_key
        return reply["refusal"]

    scope = refused(Answer(403, {"error": "insufficient_scope", "portalUrl": "/billing?grant=remote"}))
    assert scope["error"] == "insufficient_scope" and scope["message"] == "This action needs the billing:manage scope."
    assert scope["portal_url"] == f"{portal.url}/billing?grant=remote"
    limited = refused(Answer(429, {}, {"Retry-After": "30"}))
    assert (limited["error"], limited["retry_after"]) == ("rate_limited", 30)
    assert refused(Answer(503, {"error": "stripe_unavailable"}))["error"] == "stripe_unavailable"
    revoked = refused(Answer(403, {"error": "remote_spending_revoked", "actor": "admin", "recovery": "reconnect"}))
    assert (revoked["error"], revoked["actor"], revoked["recovery"]) == (
        "remote_spending_revoked", "admin", "reconnect")
    business = refused(Answer(403, {"error": "cli_billing_disabled", "code": "remote_spending_disabled",
                                    "recovery": "enable_account_toggle"}))
    assert (business["error"], business["message"], business["code"]) == (
        "cli_billing_disabled", "cli_billing_disabled", "remote_spending_disabled")
    page = refused(Answer(200, "<html>portal</html>"))
    assert page["error"] == "endpoint_unavailable"


def test_charge_status_quotes_the_id_and_reads_the_outcome(backend: Client, portal: PortalStandIn) -> None:
    status = backend.ok("billing.charge_status", {"charge_id": "ch/../1"})
    assert portal.seen[-1].path == "/api/billing/charge/ch%2F..%2F1"
    assert status == {"charge": {"kind": "settled", "amount_usd": "25.5", "settled_at": "2026-12-15T00:00:00Z"}}
    portal.scripted[("GET", "/api/billing/charge/")] = Answer(200, {"status": "failed", "reason": "card_declined"})
    assert backend.ok("billing.charge_status", {"charge_id": "ch_2"})["charge"] == {
        "kind": "failed", "amount_usd": None, "reason": "card_declined"}
    portal.scripted[("GET", "/api/billing/charge/")] = Answer(200, {"status": "pending"})
    assert backend.ok("billing.charge_status", {"charge_id": "ch_3"})["charge"] == {"kind": "pending"}
    assert backend.fails("billing.charge_status", {"charge_id": "  "}) == "invalid_params"


def test_auto_reload_and_keep_going_patch_mains_bodies(backend: Client, portal: PortalStandIn) -> None:
    saved = backend.ok("billing.auto_reload", {"enabled": True, "threshold_usd": "5", "reload_to_usd": "20.00"})
    assert saved == {"refusal": None}
    assert (portal.seen[-1].method, portal.seen[-1].path, portal.seen[-1].body) == (
        "PATCH", "/api/billing/auto-top-up", {"enabled": True, "threshold": 5.0, "topUpAmount": 20.0})
    assert backend.ok("billing.keep_going_on_credits", {"enabled": False}) == {"refusal": None}
    assert portal.seen[-1].body == {"enabled": False}
    portal.scripted[("PATCH", "/api/billing/auto-top-up")] = Answer(403, {"error": "role_required"})
    off = backend.ok("billing.auto_reload", {"enabled": False, "threshold_usd": "5", "reload_to_usd": "20"})
    assert off["refusal"]["error"] == "role_required"


def test_signed_out_is_refused_before_any_request(tmp_path: Path, portal: PortalStandIn) -> None:
    client = Client(tmp_path)
    try:
        reply = client.ok("billing.charge", {"amount_usd": "10"})
        assert reply["refusal"]["error"] == "invalid_token" and reply["charge_id"] is None
        assert client.ok("billing.keep_going_on_credits", {"enabled": True})["refusal"]["error"] == "invalid_token"
    finally:
        client.close()
    assert portal.seen == []


def _signed_in_again(backend: Client, portal: PortalStandIn, grant: str) -> dict:
    """Ask for Remote Spending, approve it in the 'browser' with *grant*, and answer the finished step."""
    started = backend.ok("providers.login", {"id": "nous", "step_up": True})
    attempt = started["attempt"]
    browser = backend.until("providers.poll", lambda row: row["step"]["kind"] != "working", {"attempt": attempt})
    assert browser["step"]["kind"] == "browser" and browser["step"]["code"] == "ABCD-EFGH"
    portal.grant = grant
    return backend.until("providers.poll", lambda row: row["step"]["kind"] in ("done", "failure"),
                         {"attempt": attempt}, timeout=20)["step"]


def test_remote_spending_step_up_asks_for_billing_manage_on_the_same_portal_and_client(
        backend: Client, portal: PortalStandIn, tmp_path: Path) -> None:
    done = _signed_in_again(backend, portal, "inference:invoke billing:manage")
    assert done["kind"] == "done" and done["remote_spending"] is True
    asked = next(r for r in portal.seen if r.path == "/api/oauth/device/code").body
    assert asked["client_id"] == "hermes-cli"
    assert set(asked["scope"].split()) == {"inference:invoke", "billing:manage", "cloud_agents:manage"}
    stored = json.loads((tmp_path / "auth.json").read_text())["providers"]["nous"]
    assert "billing:manage" in stored["scope"].split() and stored["portal_base_url"] == portal.url
    # The replayed change goes out with the new token.
    assert backend.ok("billing.keep_going_on_credits", {"enabled": True}) == {"refusal": None}
    assert portal.seen[-1].bearer == stored["access_token"]


def test_a_step_up_the_portal_narrows_reads_as_not_granted(backend: Client, portal: PortalStandIn) -> None:
    done = _signed_in_again(backend, portal, "inference:invoke")
    assert done["kind"] == "done" and done["remote_spending"] is False


def test_only_a_signed_in_nous_account_steps_up(tmp_path: Path, portal: PortalStandIn) -> None:
    client = Client(tmp_path)
    try:
        assert client.fails("providers.login", {"id": "nous", "step_up": True}) == "conflict"
        assert client.fails("providers.login", {"id": "openrouter", "step_up": True}) == "invalid_params"
    finally:
        client.close()
    assert portal.seen == []


def test_the_overview_carries_what_the_plans_view_acts_on(backend: Client, portal: PortalStandIn) -> None:
    """Tier ids and order (upgrade vs scheduled downgrade), the pending change, and who may change the plan
    (main's subscription_state_from_payload and OrgRoleCapability)."""
    org = {"id": "org-1", "slug": "acme", "name": "Acme", "role": "MEMBER"}
    portal.scripted[("GET", "/api/billing/subscription")] = Answer(200, {
        "org": org, "canChangePlan": True, "context": "personal",
        "current": {"tierId": "super", "tierName": "Super", "pendingDowngradeTierName": "Plus",
                    "pendingDowngradeAt": "2027-01-01T00:00:00Z", "cancelAtPeriodEnd": False},
        "tiers": [{"tierId": "plus", "name": "Plus", "tierOrder": 1, "dollarsPerMonthDisplay": "20"},
                  {"tierId": "super", "name": "Super", "tierOrder": 2, "isCurrent": True},
                  {"tierId": "old", "name": "Legacy", "tierOrder": 3, "isEnabled": False}]})
    state = backend.ok("billing.state")
    assert [(t["tier_id"], t["tier_order"], t["current"]) for t in state["tiers"]] == [
        ("plus", 1, False), ("super", 2, True)]
    assert state["org_id"] == "org-1"
    assert (state["pending_tier_name"], state["pending_at"]) == ("Plus", "2027-01-01T00:00:00Z")
    assert state["can_change_plan"] is True and state["team"] is False
    # A retired tier is still listed while it is the plan the subscription names (main's findCurrentTier by id).
    portal.scripted[("GET", "/api/billing/subscription")] = Answer(200, {
        "org": org, "current": {"tierId": "old", "tierName": "Legacy"},
        "tiers": [{"tierId": "plus", "name": "Plus", "tierOrder": 1},
                  {"tierId": "old", "name": "Legacy", "tierOrder": 3, "isEnabled": False}]})
    state = backend.ok("billing.state")
    assert [(t["tier_id"], t["current"]) for t in state["tiers"]] == [("plus", False), ("old", True)]
    # Without the Portal's answer a MEMBER may not change the plan (main's legacy role rule).
    portal.scripted[("GET", "/api/billing/subscription")] = Answer(200, {"org": org, "context": "team"})
    state = backend.ok("billing.state")
    assert state["can_change_plan"] is False and state["team"] is True


@pytest.mark.parametrize(("raw", "shown"), [({"enabled": True}, True), ({"enabled": False}, False), (None, None),
                                            ({"enabled": "true"}, None), ({}, None), (True, None)])
def test_keep_going_on_credits_reads_only_the_portals_enabled_flag(
        backend: Client, portal: PortalStandIn, raw: object, shown: bool | None) -> None:
    """main test_state_keep_going_on_credits_parses_bools_only: `{enabled: bool}` is the setting; anything else
    (absent: an older Portal, not an admin, another plan) shows no switch."""
    portal.scripted[("GET", "/api/billing/state")] = Answer(200, {"org": {"name": "Acme"}, "keepGoingOnCredits": raw})
    assert backend.ok("billing.state")["keep_going"] is shown


def test_the_monthly_cap_carries_what_was_spent_and_whether_it_is_the_default(backend: Client,
                                                                              portal: PortalStandIn) -> None:
    """main _parse_monthly_cap: limit, spent this month, and the Portal's default ceiling flag."""
    portal.scripted[("GET", "/api/billing/state")] = Answer(200, {"org": {"name": "Acme"}, "monthlyCap": {
        "limitUsd": "1000", "spentThisMonthUsd": "180", "isDefaultCeiling": True}})
    state = backend.ok("billing.state")
    assert (state["monthly_cap_usd"], state["monthly_spent_usd"], state["monthly_cap_default"]) == ("1000", "180", True)
    portal.scripted[("GET", "/api/billing/state")] = Answer(200, {"org": {"name": "Acme"}})
    state = backend.ok("billing.state")
    assert (state["monthly_cap_usd"], state["monthly_spent_usd"], state["monthly_cap_default"]) == (None, None, False)
