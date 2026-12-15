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
    assert status == {"status": "settled", "amount_usd": "25.5", "settled_at": "2026-12-15T00:00:00Z",
                      "reason": None, "refusal": None}
    portal.scripted[("GET", "/api/billing/charge/")] = Answer(200, {"status": "failed", "reason": "card_declined"})
    assert backend.ok("billing.charge_status", {"charge_id": "ch_2"})["reason"] == "card_declined"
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
