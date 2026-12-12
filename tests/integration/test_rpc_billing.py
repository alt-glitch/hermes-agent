"""Billing reads the profile's grant and exposes a strict summary only."""

import json
from pathlib import Path

import httpx
import pytest

from hermes.core.home import Home
from hermes.rpc import assembly
from hermes.rpc import methods as m
from hermes.rpc.handlers import billing
from hermes.rpc.server import Call, Connection


def test_private_billing_grant_and_profile_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    auth = tmp_path / "auth.json"
    app = assembly.start(Home.at(tmp_path))
    call = Call(Connection(send=lambda text: None), app.services)
    held = {"access_token": "fictional-session", "expires_at": "2099-01-01T00:00:00Z",
            "portal_base_url": "http://127.0.0.1:12345"}
    requests = []
    mode = "ready"

    def mock(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer fictional-session"
        assert request.url.host == "127.0.0.1" and request.url.port == 12345
        requests.append(request.url.path)
        org = {"id": "org-test", "slug": "test group"}
        if request.url.path == "/api/billing/state":
            if mode == "change":
                auth.write_text("{}")
            return httpx.Response(200, json={"org": org, "balanceUsd": "0.00", "autoReload": {"enabled": False},
                                             "card": {"last4": "private"}, "private": "fictional-session"})
        if mode == "outage":
            return httpx.Response(503)
        return httpx.Response(200, json={"org": org, "current": {"tierName": "test", "creditsRemaining": 0},
                                         "tiers": [{"name": "test", "dollarsPerMonthDisplay": 0, "isCurrent": True}]})

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(**kw, transport=httpx.MockTransport(mock)))
    try:
        assert billing.state(call, m.Empty()).status == "signed_out"
        for override, status in (({"auth_method": "anonymous"}, "guest"),
                                 ({"portal_base_url": "https://invalid.example/"}, "unavailable")):
            auth.write_text(json.dumps({"providers": {"nous": {**held, **override}}}))
            assert billing.state(call, m.Empty()).status == status
        assert not requests
        auth.write_text(json.dumps({"providers": {"nous": held}}))
        summary = billing.state(call, m.Empty())
        assert summary.status == "ready" and summary.balance_usd == "0.00"
        assert summary.plan == "test" and summary.credits_remaining == "0"
        assert summary.tiers[0].price_usd == "0" and summary.auto_refill is False
        assert summary.portal_url == "http://127.0.0.1:12345/orgs/test%20group/billing"
        assert "private" not in repr(summary) and "fictional-session" not in repr(summary)
        mode = "outage"
        summary = billing.state(call, m.Empty())
        assert summary.balance_usd == "0.00" and summary.plan is None
        mode = "change"
        assert billing.state(call, m.Empty()).status == "unavailable"
        assert requests[-1] == "/api/billing/state"
    finally:
        app.close()
