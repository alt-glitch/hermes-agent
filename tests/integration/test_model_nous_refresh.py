"""Nous runtime grant lifetime, as distinct from read-only credential inspection."""

import json
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

import pytest
from tests.property.test_model_credentials_refresh import jwt

from hermes.model import AssistantTurn, Caller, ChatRequest, Finish, ModelError, Route, RouteRequest, resolve
from hermes.model.credentials import AuthStore, TokenReply, TokenRequest

NOW = 1_900_000_000
CHAT = ChatRequest(({"role": "user", "content": "hello"},), ())


@pytest.mark.parametrize("ttl,override,refresh", [
    (1799, "", True), (1800, "", True), (1801, "", False),
    (1800, "bad", True), (60, "1", True), (61, "1", True),
    (120, "1", True), (121, "1", False),
    (2400, "2400", True), (2401, "2400", False),
])
def test_only_inference_reserves_the_requested_lifetime(
        tmp_path: Path, ttl: int, override: str, refresh: bool) -> None:
    store = AuthStore.at(tmp_path)
    old, new = jwt(NOW + ttl), jwt(NOW + 7200, 1)
    store.path.write_text(json.dumps({"version": 1, "providers": {"nous": {
        "access_token": old, "agent_key": old, "refresh_token": "synthetic-1",
        "scope": "inference:invoke cloud_agents:manage"}}}))
    events = []
    env = {"HERMES_NOUS_MIN_KEY_TTL_SECONDS": override} if override else {}

    def post(request: TokenRequest) -> TokenReply:
        assert request.url == "https://portal.nousresearch.com/api/oauth/token"
        assert dict(request.headers)["x-nous-refresh-token"] == "synthetic-1"
        events.append("refresh")
        return TokenReply(200, json.dumps({"access_token": new, "refresh_token": "synthetic-2",
                                      "expires_in": 7200, "scope": "inference:invoke cloud_agents:manage"}).encode())

    def send(route: Route, request: ChatRequest, environ: Mapping[str, str], **kwargs: object) -> AssistantTurn:
        events.append("old" if route.api_key.reveal() == old else "new")
        assert route.api_key.reveal() in (old, new)
        return AssistantTurn("answer", (), Finish.STOP)

    before = store.path.read_bytes()
    route = resolve(RouteRequest(provider="nous", model="deepseek/deepseek-v4.1-flash"), env, auth=store.read())
    assert store.path.read_bytes() == before
    with closing(Caller(route, env, store=store, post=post, send=send, wall=lambda: NOW)) as caller:
        assert not events
        caller.complete(CHAT)
        caller.complete(CHAT)
    assert events == (["refresh", "new", "new"] if refresh else ["old", "old"])


@pytest.mark.parametrize("change", ["offline", "expired", "replace", "signout"])
def test_preflight_stops_before_inference_and_preserves_the_active_account(
        tmp_path: Path, change: str) -> None:
    store = AuthStore.at(tmp_path)
    old, other = jwt(NOW + 1200), jwt(NOW + 7200, 1)
    state = {"access_token": old, "agent_key": old, "refresh_token": "synthetic-1",
             "scope": "inference:invoke cloud_agents:manage"}
    store.path.write_text(json.dumps({"version": 1, "providers": {"nous": state}}))
    events = []
    expired = jwt(NOW - 1, 2)

    def post(request: TokenRequest) -> TokenReply:
        events.append("refresh")
        if change == "expired":
            return TokenReply(200, json.dumps({"access_token": expired, "refresh_token": "rotated"}).encode())
        return TokenReply(503, b"{}")

    def send(route: Route, request: ChatRequest, environ: Mapping[str, str], **kwargs: object) -> AssistantTurn:
        pytest.fail("Inference was sent despite failing preflight")

    route = resolve(RouteRequest(provider="nous", model="deepseek/deepseek-v4.1-flash"), {}, auth=store.read())
    with closing(Caller(route, {}, store=store, post=post, send=send, wall=lambda: NOW)) as caller:
        if change in ("signout", "replace"):
            replacement = dict(state, access_token=other, agent_key=other, refresh_token="synthetic-2")
            providers = {"nous": replacement} if change == "replace" else {}
            store.path.write_text(json.dumps({"version": 1, "providers": providers}))
        with pytest.raises(ModelError) as stopped:
            caller.complete(CHAT)
    assert old not in str(stopped.value) and "synthetic-" not in str(stopped.value)
    assert events == (["refresh"] if change in ("offline", "expired") else [])
    active = store.read().provider_state("nous")
    if change == "signout":
        assert active is None
    elif change == "expired":
        assert active and "refresh_intent" not in active
        assert active["refresh_token"] == "rotated"
        assert active["access_token"] == expired
    else:
        assert active and "refresh_intent" not in active
        assert active["refresh_token"] == ("synthetic-2" if change == "replace" else "synthetic-1")
        assert active["access_token"] == (other if change == "replace" else old)
