"""Desktop sign-in upgrades only this profile's existing free login, with a scripted Portal."""

import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.test_model_signin import DEVICE, GRANTED, NOUS_TOKEN

from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.model.credentials import AuthStore, TokenReply, TokenRequest, signin
from hermes.model.credentials.login import free_tier, nous
from hermes.rpc import assembly
from hermes.rpc import methods as m
from hermes.rpc.handlers import providers
from hermes.rpc.server import Call, Connection

ORIGIN = "https://portal.example"
GUEST = {"auth_method": "anonymous", "anon_token": "anon_scripted", "portal_base_url": ORIGIN}
ACCOUNT = {"access_token": "access_scripted", "refresh_token": "refresh_scripted", "portal_base_url": ORIGIN,
           "auth_method": "oauth_device_code"}
UPGRADE = m.LoginStart(id="nous", upgrade=True)


@pytest.fixture
def call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Call]:
    for key in ("HOME", "USERPROFILE", "HERMES_HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("HERMES_PORTAL_BASE_URL", ORIGIN)
    signin.set_login(AuthStore.at(tmp_path), "nous", GUEST)
    app = assembly.start(Home.at(tmp_path))
    connection = Connection(send=lambda _: None)
    try:
        yield Call(connection, app.services)
    finally:
        app.dispatcher.closed(connection)
        app.close()


def _end(call: Call, attempt: str) -> m.LoginStep:
    assert call.connection.login
    assert call.connection.login[1].wait(timeout=seconds(3)).kind in signin.TERMINAL
    step = providers.poll(call, m.LoginRef(attempt=attempt)).step
    assert "scripted" not in repr(step) and "private response" not in repr(step)
    return step


@pytest.mark.parametrize("status", [200, 503])
def test_only_an_explicit_upgrade_moves_the_guest_after_device_approval(
        call: Call, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    sent = []
    store = AuthStore.at(tmp_path)
    records = tmp_path / "shared/guest_handoff.json"

    def claim(request: TokenRequest) -> TokenReply:
        assert store.read().provider_state("nous") == ACCOUNT
        assert records.exists() and "anon_scripted" in records.read_text()
        assert dict(request.headers)["authorization"] == "Bearer access_scripted"
        assert "(desktop;" in dict(request.headers)["user-agent"]
        assert json.loads(request.body) == {"token": "anon_scripted"}
        sent.append(request.url)
        if status == 503:
            return TokenReply(503, b'{"error":"private response"}')
        return TokenReply(200, b'{"status":"claimed","connectors":{"kind":"moved","moved_toolkits":["github"],'
                               b'"dropped_toolkits":["google_calendar"]}}')

    def upgrade(console, post, *, timeout, open_browser, previous):
        assert previous == GUEST and not open_browser and post is claim
        return free_tier.Upgraded(dict(ACCOUNT), "")

    monkeypatch.setattr(providers, "transport", lambda: claim)
    monkeypatch.setattr(free_tier, "upgrade", upgrade)
    step = _end(call, providers.login(call, UPGRADE).attempt)
    assert isinstance(step, m.LoginDone)
    assert sent == [ORIGIN + "/api/anonymous/claim"]
    assert step.transfer and not step.transfer.probably_moved
    record, = json.loads(records.read_text())["records"].values()
    if status == 200:
        assert step.transfer.lines == ("Your apps moved to your account: GitHub.",
                                       "Reconnect in your account: Google Calendar.")
        assert step.transfer.dropped_toolkits == ("google_calendar",)
        assert record["state"] == "claimed" and "anon_token" not in record
    else:
        assert "hermes auth upgrade" in step.transfer.lines[0]
        assert record["state"] == "retrying" and record["anon_token"] == "anon_scripted"
    assert store.read().provider_state("nous") == ACCOUNT
    assert not next(a for a in providers.accounts(call, m.Empty()).accounts if a.id == "nous").free_tier
    assert len(sent) == 1


@pytest.mark.parametrize("case", ["cancel", "replaced", "not-requested", "borrowed", "new-guest"])
def test_an_abandoned_or_mismatched_upgrade_never_replaces_a_guest(
        call: Call, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    entered, release = threading.Event(), threading.Event()
    store = AuthStore.at(tmp_path)
    sent = []

    def approve(*a, **kw):
        entered.set()
        assert release.wait(3)
        return dict(ACCOUNT)

    monkeypatch.setattr(nous, "sign_in", approve)
    monkeypatch.setattr(free_tier, "upgrade", lambda *a, **kw: free_tier.Upgraded(approve(), ""))
    monkeypatch.setattr(providers, "transport", lambda: lambda req: sent.append(req))
    if case == "new-guest":
        store.clear_login("nous")
    if case == "borrowed":
        child = tmp_path / "profiles/work"
        child.mkdir(parents=True)
        monkeypatch.setattr(call.services, "home", Home.at(child))
    params = m.LoginStart(id="nous", upgrade=case not in ("not-requested", "new-guest"))
    before = store.path.read_bytes()
    try:
        attempt = providers.login(call, params).attempt
        assert call.connection.login
        pending = call.connection.login[1]
        if case in ("not-requested", "borrowed"):
            assert isinstance(_end(call, attempt), m.LoginFailure)
            assert not entered.is_set()
        else:
            assert entered.wait(2)
            if case == "cancel":
                providers.cancel(call, m.LoginRef(attempt=attempt))
            else:
                signin.set_login(store, "nous", {**GUEST, "anon_token": "anon_other"})
                before = store.path.read_bytes()
            release.set()
            if case == "cancel":
                assert isinstance(pending.wait(timeout=seconds(3)), signin.Cancelled)
            else:
                assert isinstance(_end(call, attempt), m.LoginFailure)
    finally:
        release.set()
    assert store.path.read_bytes() == before and not sent
    assert not (tmp_path / "shared/guest_handoff.json").exists()
    assert not (tmp_path / "profiles/work/auth.json").exists()

@pytest.mark.parametrize("guest", [False, True])
def test_the_desktop_device_flow_uses_its_own_portal(
        call: Call, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, guest: bool) -> None:
    store = AuthStore.at(tmp_path)
    if not guest:
        store.clear_login("nous")
    sent = []

    def portal(request: TokenRequest) -> TokenReply:
        assert request.url.startswith(ORIGIN + "/")
        path = request.url.removeprefix(ORIGIN)
        sent.append(path)
        if path.endswith("/code"):
            return TokenReply(200, json.dumps(DEVICE).encode())
        if path.endswith("/token"):
            return TokenReply(GRANTED[0], json.dumps(GRANTED[1]).encode())
        assert dict(request.headers)["authorization"] == "Bearer " + NOUS_TOKEN
        return TokenReply(200, b'{"status":"claimed","connectors":{"kind":"none"}}')

    monkeypatch.setattr(providers, "transport", lambda: portal)
    step = _end(call, providers.login(call, m.LoginStart(id="nous", upgrade=guest)).attempt)
    assert isinstance(step, m.LoginDone) and bool(step.transfer) == guest
    assert NOUS_TOKEN not in repr(step)
    assert sent == ["/api/oauth/device/code", "/api/oauth/token"] + (["/api/anonymous/claim"] if guest else [])
    login = store.read().provider_state("nous")
    assert login and login["access_token"] == NOUS_TOKEN
