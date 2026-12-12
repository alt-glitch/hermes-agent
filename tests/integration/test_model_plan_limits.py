"""A plan can exclude one model permanently or pause it until an allowance resets."""

import json
import time
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from tests.e2e import failing_provider

from hermes.agent.failures import model_error
from hermes.model import Caller, ChatRequest, ModelError, RouteRequest, resolve
from hermes.model.client import _http_error
from hermes.model.credentials import AuthStore, Pool
from hermes.model.errors import Reason, classify

CHAT = ChatRequest(({"role": "user", "content": "hello"},),
                   ({"type": "function", "function": {"name": "sample", "parameters": {"type": "object"}}},))
BLOCKED = "The 'gpt-6-sol' model is not supported when using Codex with a ChatGPT account."
WINDOW = "usage_window_and_credits_exhausted"


def test_codex_excludes_only_the_rejected_model_until_auth_reset(tmp_path: Path) -> None:
    store = AuthStore.at(tmp_path)
    row = Pool(store, "openai-codex", {}).add("synthetic")
    request = RouteRequest(provider="openai-codex", model="gpt-6-sol")
    log = tmp_path / "events"
    server = failing_provider.serve([{"status": 400, "body": {"error": {"message": BLOCKED}}}], log)
    env = {"HERMES_CODEX_BASE_URL": f"http://127.0.0.1:{server.server_port}/backend-api/codex"}
    route = resolve(request, env, auth=store.read())
    start = time.time()
    try:
        with closing(Caller(route, env, store=store)) as caller, pytest.raises(ModelError) as failure:
            caller.complete(CHAT)
    finally:
        server.shutdown()
        server.server_close()
    assert failure.value.classified.reason is Reason.model_entitlement
    assert [r["status"] for r in failing_provider.requests(log)] == [400]
    raw = json.loads(store.path.read_text())["credential_pool"]["openai-codex"][0]
    assert raw["model_cooldown_kinds"] == {route.model: "entitlement"}
    assert start <= raw["model_cooldowns"][route.model] - 365 * 86400 <= time.time()
    assert not resolve(request, env, auth=store.read()).api_key
    other = RouteRequest(provider="openai-codex", model="gpt-5.5")
    assert resolve(other, env, auth=store.read()).api_key == route.api_key
    Pool(store, "openai-codex", env).reset(row.id)
    assert resolve(request, env, auth=store.read()).api_key == route.api_key
    assert classify(400, "The temperature parameter is not supported for this account").reason \
        is not Reason.model_entitlement
    assert classify(404, BLOCKED).reason is not Reason.model_entitlement


@pytest.mark.parametrize("source", ["message", "display", "nested"])
def test_nous_never_automatically_uses_a_paid_fallback_after_a_window_refusal(
        tmp_path: Path, source: str) -> None:
    store = AuthStore.at(tmp_path)
    now = int(time.time())
    gauges = [
        {"id": "month", "used_bp": 10000, "scope": "all", "resets_at_ms": (now + 20 * 86400) * 1000},
        {"id": "day", "used_bp": 10000, "scope": "all", "resets_at_ms": (now + 3600) * 1000},
        {"id": "max", "used_bp": 10000, "scope": "top_tier", "resets_at_ms": (now + 22 * 86400) * 1000},
    ]
    message, display = "Usage limit reached. Try again in 5 hours.", "Plan allowance reached. Retry later."
    error = {"message": message, "code": WINDOW}
    if source == "nested":
        error["display_message"] = display
    body = {"error": error, **({"display_message": display} if source == "display" else {})}
    log = tmp_path / "events"
    headers = {"X-Nous-Credits-Window-Gauges": json.dumps(gauges)}
    server = failing_provider.serve([{"status": 402, "body": body, "headers": headers}, {"text": "paid"}], log)
    url = f"http://127.0.0.1:{server.server_port}/v1"
    Pool(store, "nous", {}).add("synthetic")
    env = {"NOUS_INFERENCE_BASE_URL": url}
    backup = RouteRequest(provider="custom", base_url=url, model="backup", api_key="synthetic-backup")
    request = RouteRequest(provider="nous", model="deepseek/deepseek-v4.1-flash")
    route = resolve(request, env, auth=store.read())
    try:
        with (closing(Caller(route, env, store=store, chain=(backup,), wait=lambda *_: False)) as caller,
              pytest.raises(ModelError) as failure):
            caller.complete(CHAT)
    finally:
        server.shutdown()
        server.server_close()
    assert [r["status"] for r in failing_provider.requests(log)] == [402]
    found = failure.value.classified
    assert found.reason is Reason.billing and not found.fallback
    words = model_error(found, route, attempts=1, partial=False, home=str(tmp_path))
    assert words.startswith((message if source == "message" else display) + "\n\n")
    raw = json.loads(store.path.read_text())["credential_pool"]["nous"][0]
    assert raw["model_cooldowns"] == {route.model: now + 20 * 86400}
    assert raw["model_cooldown_kinds"] == {route.model: "window"}
    assert not resolve(request, env, auth=store.read()).api_key
    other = RouteRequest(provider="nous", model="free")
    assert resolve(other, env, auth=store.read()).api_key == route.api_key
    assert classify(402, message, code=WINDOW).fallback  # Another provider, same words.


def test_a_copied_phrase_or_error_code_cannot_decide_an_unrelated_accounts_plan() -> None:
    assert classify(None, BLOCKED).reason is not Reason.model_entitlement
    route = resolve(RouteRequest(provider="custom", model="other", base_url="https://notnousresearch.com/v1"), {})
    reply = httpx.Response(402, json={"error": {"code": WINDOW, "message": "Usage limit, retry in 20 min"}})
    classified = _http_error(reply, route)
    assert classified.reason is Reason.rate_limit and classified.fallback


def test_top_tier_window_needs_a_valid_all_models_gauge_and_no_admission() -> None:
    route = resolve(RouteRequest(provider="nous", model="choice"), {})
    now = int(time.time())
    clear: dict[str, object] = {"id": "all", "scope": "all", "used_bp": 8000}
    full: dict[str, object] = {"id": "top", "scope": "top_tier", "used_bp": 10000, "resets_at_ms": (now + 200) * 1000}
    data = {"error": {"code": WINDOW, "message": "Plan paused"}}

    def reset(gauges: list[dict[str, object]], spend: str = "") -> float | None:
        headers = {"x-nous-credits-window-gauges": json.dumps(gauges), "x-nous-credits-spend-source": spend}
        found = _http_error(httpx.Response(402, json=data, headers=headers), route)
        assert found.usage_window and not found.fallback
        return found.resets_at

    assert reset([full]) is None
    assert reset([clear, full]) == now + 200
    assert reset([clear, full], spend="included") is None
    assert reset([clear, full], spend="unknown") == now + 200
    assert reset([clear, {**full, "id": "all"}]) is None
    assert reset([clear, {**full, "used_bp": True}]) is None
    assert reset([clear, {**full, "scope": ["all"]}]) is None
    assert reset([clear, {**full, "resets_at_ms": 10**40}]) is None


def test_only_the_active_owners_paid_login_can_settle_its_inference_metadata(tmp_path: Path) -> None:
    from tests.property.test_model_credentials_refresh import jwt

    from hermes.core.secret import Secret
    from hermes.core.units import epoch_seconds
    from hermes.model.credentials.login import nous

    now = epoch_seconds(time.time())
    token = jwt(now + 3600)
    profile = tmp_path / "profiles" / "desk"
    profile.mkdir(parents=True)
    owner, borrower = AuthStore.at(tmp_path), AuthStore.at(profile)
    login = {"access_token": token, "refresh_token": "synthetic", "scope": "inference:invoke",
             "inference_base_url": "http://invalid.invalid/path", "tls": {"ca_bundle": "trusted.pem"}}
    owner.path.write_text(json.dumps({"providers": {"nous": login}}))
    before = owner.path.read_bytes()
    override = {"NOUS_INFERENCE_BASE_URL": "http://127.0.0.1:9"}
    assert borrower.read().borrows("nous")
    nous.prepare_inference(borrower, Secret(token), override, now)
    assert owner.path.read_bytes() == before and not borrower.path.exists()
    nous.prepare_inference(owner, Secret("old-key"), override, now)
    assert owner.path.read_bytes() == before
    nous.prepare_inference(owner, Secret(token), override, now)
    updated = json.loads(owner.path.read_text())["providers"]["nous"]
    assert updated["agent_key"] == updated["access_token"] == token
    assert updated["refresh_token"] == login["refresh_token"]
    assert updated["inference_base_url"] == nous.INFERENCE
    assert updated["tls"] == {"ca_bundle": "trusted.pem", "insecure": False}
    settled = owner.path.read_bytes()
    nous.prepare_inference(owner, Secret(token), override, epoch_seconds(now + 10))
    assert owner.path.read_bytes() == settled
