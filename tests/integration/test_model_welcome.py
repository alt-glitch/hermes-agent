"""A saved trial can serve a chat without overriding a provider the user has since selected."""

import base64
import json
import time
from contextlib import closing
from pathlib import Path

import pytest

from hermes.core.endpoint import Endpoint
from hermes.core.home import Home
from hermes.model import Caller, ChatRequest, ModelError, RouteRequest, resolve
from hermes.model.credentials import AuthStore, TokenReply, TokenRequest
from hermes.model.credentials.login import nous
from hermes.model.errors import Classified, Reason
from hermes.model.routing import RouteError
from hermes.model.types import AssistantTurn, Finish, Route
from hermes.services.setup.first_run import provider_configured

PORTAL = "http://127.0.0.1:9"
ENV = {"HERMES_PORTAL_BASE_URL": PORTAL}
GUEST = {"anon_token": "anon_scripted", "auth_method": "anonymous", "welcome_claim": True,
         "portal_base_url": PORTAL}
CHAT = ChatRequest(({"role": "user", "content": "first chat"},), ())


def _token(serial: int, scope: str = "inference:invoke") -> str:
    now = int(time.time())
    claims = {"iat": now, "exp": now + 900, "scope": scope, "jti": serial}
    encoded = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"e30.{encoded}.scripted"


def _reply(token: str) -> TokenReply:
    return TokenReply(200, json.dumps({"access_token": token, "expires_in": 900}).encode())


def _store(path: Path, **state: object) -> AuthStore:
    (path / "auth.json").write_text(json.dumps({"providers": {"nous": {**GUEST, **state}}}))
    return AuthStore.at(path)


def test_first_chat_exchanges_a_saved_claim_once_and_reuses_the_result(tmp_path: Path) -> None:
    store = _store(tmp_path)
    before = store.path.read_bytes()
    seen: list[str] = []
    token = _token(1)

    def post(request: TokenRequest) -> TokenReply:
        assert request.url == f"{PORTAL}/api/anonymous/token"
        data = json.loads(request.body)
        assert data["token"] == "anon_scripted" and data["purpose"] == "inference"
        seen.append("exchange")
        return _reply(token)

    def send(route: Route, *args: object, **kwargs: object) -> AssistantTurn:
        assert route.api_key.reveal() == token
        assert route.model == "nous/welcome" and route.endpoint == Endpoint.parse(nous.WELCOME)
        seen.append("chat")
        return AssistantTurn("hello", (), Finish.STOP)

    assert provider_configured(Home.at(tmp_path), ENV)
    for index, model in enumerate(("", "old-template-model")):
        route = resolve(RouteRequest(model=model), ENV, auth=store.read())
        assert route.provider == "nous" and route.model == "nous/welcome"
        assert "anon_scripted" not in repr(route)
        with closing(Caller(route, ENV, store=store, post=post, send=send)) as caller:
            if index == 0:
                assert not seen and store.path.read_bytes() == before
            assert caller.complete(CHAT).text == "hello"
    assert seen == ["exchange", "chat", "chat"]
    state = store.read().provider_state("nous")
    assert state and state["access_token"] == token
    assert not (tmp_path / "config.yaml").exists()


@pytest.mark.parametrize("failure", ["timeout", "wrong-scope", "replaced", "logout"])
def test_a_failed_exchange_never_remints_or_sends_the_claim_to_inference(
        tmp_path: Path, failure: str) -> None:
    store = _store(tmp_path)
    route = resolve(RouteRequest(), ENV, auth=store.read())
    calls: list[str] = []

    def post(request: TokenRequest) -> TokenReply:
        calls.append(request.url)
        if failure == "timeout":
            raise TimeoutError("synthetic-secret")
        if failure == "replaced":
            store.transact(lambda doc: doc["providers"].update(nous={"refresh_token": "protected"}))
        return _reply(_token(1, "connectors" if failure == "wrong-scope" else "inference:invoke"))

    if failure == "logout":
        store.transact(lambda doc: doc.update(providers={}))
    actual = Caller(route, ENV, store=store, post=post, send=lambda *a, **kw: pytest.fail("chat"))
    with closing(actual), pytest.raises(ModelError) as exc:
        actual.complete(CHAT)
    assert "synthetic-secret" not in str(exc.value) and "anon_scripted" not in str(exc.value)
    assert calls == ([] if failure == "logout" else [f"{PORTAL}/api/anonymous/token"])
    state = store.read().provider_state("nous")
    if failure == "replaced":
        assert state == {"refresh_token": "protected"}
    elif failure == "logout":
        assert state is None
    else:
        assert state == GUEST


def test_expired_inference_key_is_exchanged_at_most_once_after_a_401(tmp_path: Path) -> None:
    initial, replacement = _token(1), _token(2)
    store = _store(tmp_path, access_token=initial)
    route = resolve(RouteRequest(provider="nous", model="template"), ENV, auth=store.read())
    tokens: list[str] = []

    requests: list[str] = []

    def post(request: TokenRequest) -> TokenReply:
        requests.append(request.url)
        return _reply(replacement)

    def send(route: Route, *args: object, **kwargs: object) -> AssistantTurn:
        assert route.endpoint == Endpoint.parse(nous.WELCOME)
        tokens.append(route.api_key.reveal())
        raise ModelError(Classified(Reason.auth, status=401))

    with closing(Caller(route, ENV, store=store, post=post, send=send)) as caller, pytest.raises(ModelError):
        caller.complete(CHAT)
    assert requests == [f"{PORTAL}/api/anonymous/token"]
    assert tokens == [initial, replacement]
    state = store.read().provider_state("nous")
    assert state and state["anon_token"] == "anon_scripted"


def test_disabled_connector_and_overridden_routes_never_receive_a_guest_key(tmp_path: Path) -> None:
    for enabled, claimed in ((False, True), (True, False)):
        store = _store(tmp_path, welcome_claim=claimed, access_token=_token(1))
        request = RouteRequest(provider="auto", model="template", config={"nous": {"guest": enabled}})
        with pytest.raises(RouteError):
            resolve(request, ENV, auth=store.read())
    store = _store(tmp_path, access_token=_token(1))
    override = RouteRequest(provider="nous", model="choice", base_url="https://other.invalid/v1")
    assert not resolve(override, ENV, auth=store.read()).api_key
    own = resolve(RouteRequest(model="choice"), {"OPENROUTER_API_KEY": "sk-synthetic"}, auth=store.read())
    assert own.provider == "openrouter" and own.model == "choice"
    paid = resolve(RouteRequest(provider="nous", model="choice"), {"NOUS_API_KEY": "sk-synthetic"}, auth=store.read())
    assert paid.api_key.reveal() == "sk-synthetic" and paid.endpoint == Endpoint.parse(nous.INFERENCE)
    assert paid.model == "choice"


def test_a_manual_paid_key_wins_over_a_guest_mirror(tmp_path: Path) -> None:
    store = _store(tmp_path, access_token=_token(1))
    rows = [{"id": "old", "auth_type": "oauth", "source": "device_code", "priority": 0},
            {"id": "paid", "auth_type": "api_key", "source": "manual", "access_token": "synthetic-paid", "priority": 1}]
    store.transact(lambda doc: doc.update(credential_pool={"nous": rows}))
    route = resolve(RouteRequest(provider="nous", model="chosen"), ENV, auth=store.read())
    assert route.api_key.reveal() == "synthetic-paid"
    assert route.endpoint == Endpoint.parse(nous.INFERENCE) and route.model == "chosen"


@pytest.mark.parametrize("persisted", [PORTAL, None])
def test_moving_the_portal_does_not_send_a_borrowed_claim_to_another_account_service(
        tmp_path: Path, persisted: str | None) -> None:
    root = _store(tmp_path, portal_base_url=persisted)
    before = root.path.read_bytes()
    profile = tmp_path / "profiles/desk"
    profile.mkdir(parents=True)
    store = AuthStore.at(profile)
    assert store.read().borrows("nous")
    moved = {"HERMES_PORTAL_BASE_URL": "https://other.invalid"}
    route = resolve(RouteRequest(), moved, auth=store.read())

    def unexpected(request: TokenRequest) -> TokenReply:
        pytest.fail("tried to redeem the original claim at the new portal")

    with closing(Caller(route, moved, store=store, post=unexpected)) as caller, pytest.raises(ModelError):
        caller.complete(CHAT)
    assert root.path.read_bytes() == before
    assert not store.path.exists()


@pytest.mark.parametrize("service", ["inference", "connectors"])
def test_a_refresh_of_a_borrowed_guest_does_not_make_it_the_borrowers_own(
        tmp_path: Path, service: str) -> None:
    from hermes.model.credentials.connectors import Identity

    root = _store(tmp_path)
    profile = tmp_path / "profiles/desk"
    profile.mkdir(parents=True)
    store = AuthStore.at(profile)
    profile_data = b'{"version":1,"providers":{"other":{"api_key":"synthetic"}}}'
    store.path.write_bytes(profile_data)
    assert store.read().borrows("nous")
    token = _token(4, f"{service}:invoke")
    seen: list[str] = []

    def post(request: TokenRequest) -> TokenReply:
        body = json.loads(request.body)
        assert request.url == PORTAL + "/api/anonymous/token" and body["token"] == "anon_scripted"
        seen.append(body["purpose"])
        return _reply(token)

    def send(route: Route, *args: object, **kwargs: object) -> AssistantTurn:
        assert route.api_key.reveal() == token
        return AssistantTurn("ok", (), Finish.STOP)

    for active in (store, root):
        if service == "inference":
            route = resolve(RouteRequest(), ENV, auth=active.read())
            with closing(Caller(route, ENV, store=active, post=post, send=send)) as caller:
                caller.complete(CHAT)
        else:
            assert Identity(active.path.parent, ENV, "cli").access(post=post).token.reveal() == token
        assert store.path.read_bytes() == profile_data
        assert store.read().borrows("nous")
    assert seen == [service]
    assert token in root.path.read_text()


def test_connector_exchange_refuses_an_ownership_change(tmp_path: Path) -> None:
    from hermes.model.credentials.connectors import Identity, Unavailable

    root = _store(tmp_path)
    before = root.path.read_bytes()
    profile = tmp_path / "profiles/desk"
    profile.mkdir(parents=True)

    def post(request: TokenRequest) -> TokenReply:
        # Another process gave the profile its own store while the exchange was in flight.
        (profile / "auth.json").write_bytes(before)
        return _reply(_token(5, "connectors:invoke"))

    with pytest.raises(Unavailable, match="account changed"):
        Identity(profile, ENV, "cli").access(post=post)
    assert (profile / "auth.json").read_bytes() == before == root.path.read_bytes()


@pytest.mark.parametrize("guest,claim", [(False, True), (True, False)])
def test_stale_active_provider_cannot_reenable_a_disabled_trial_or_connector_only_guest(
        tmp_path: Path, guest: bool, claim: bool) -> None:
    config = {"nous": {"guest": guest}}
    (tmp_path / "config.yaml").write_text(json.dumps(config))
    store = _store(tmp_path, welcome_claim=claim, access_token=_token(2))
    store.transact(lambda data: data.update(active_provider="nous"))
    assert not provider_configured(Home.at(tmp_path), ENV)
    request = RouteRequest(model="chosen", config=config)
    with pytest.raises(RouteError):
        resolve(request, ENV, auth=store.read())
    paid = {**ENV, "NOUS_API_KEY": "synthetic-paid"}
    assert provider_configured(Home.at(tmp_path), paid)
    route = resolve(request, paid, auth=store.read())
    assert route.api_key.reveal() == "synthetic-paid" and route.endpoint == Endpoint.parse(nous.INFERENCE)
