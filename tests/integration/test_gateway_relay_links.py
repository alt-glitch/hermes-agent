"""A private Team Gateway connector. Every account operation targets the launch profile."""

import base64
import hmac
import json
import time
from pathlib import Path

import httpx
import pytest

from hermes.gateway.relay_links import RelayLinks
from hermes.rpc.server import Fail

_ENV = {
    "GATEWAY_RELAY_URL": "wss://team.invalid/internal/relay",
    "GATEWAY_RELAY_ID": "one",
    "GATEWAY_RELAY_SECRET": "private-stamp",
    "GATEWAY_RELAY_BOT_IDS": json.dumps({
        "telegram": {"username": "@team_bot"}, "discord": {"botId": "123"},
        "whatsapp": {"waNumber": "+1-555-0110"},
    }),
    "GATEWAY_RELAY_PLATFORMS": "telegram,discord,slack,whatsapp",
}


class Connector:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.users = ["123"]
        self.statuses: list[dict[str, object]] | None = None
        self.owner = "connector"
        self.state = "pending"
        self.denied = False

    def respond(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith("https://team.invalid/internal/manage/")
        path = request.url.path.removeprefix("/internal/manage/")
        self.calls.append(path)
        token = request.headers["authorization"].removeprefix("Bearer ")
        raw = base64.urlsafe_b64decode(token + "==").decode()
        identity, expiry, signature = raw.split(":")
        assert identity == "one" and int(time.time()) < int(expiry) <= int(time.time()) + 300
        assert signature == hmac.digest(b"private-stamp", f"one:{expiry}".encode(), "sha256").hex()
        if self.denied:
            return httpx.Response(307, headers={"Location": "https://unrelated.invalid"}, text=token)
        if path == "access/list":
            assert request.method == "GET"
            if self.owner == "unknown":
                return httpx.Response(503)
            if self.owner == "legacy":
                return httpx.Response(404)
            return httpx.Response(200, json={"managedBy": self.owner})
        assert request.method == "POST"
        body = json.loads(request.content)
        if path == "link-status":
            platform, = body["platforms"]
            if self.statuses is not None:
                return httpx.Response(200, json={"statuses": self.statuses})
            users = [{"platformUserId": user, "handle": f"user_{user}"} for user in self.users]
            return httpx.Response(200, json={"statuses": [
                {"platform": "other", "accounts": [{"platformUserId": "unrelated"}]},
                {"platform": platform, "accounts": users}]})
        if path == "link":
            assert body["platform"] in _ENV["GATEWAY_RELAY_PLATFORMS"].split(",")
            return httpx.Response(200, json={"code": "XYZ-99", "expiresAt": "2099-01-01T00:00:00Z"})
        if path == "link/state":
            assert body == {"code": "XYZ-99"}
            return httpx.Response(200, json={"state": self.state})
        assert path == "unlink" and body["platform"] == "telegram"
        self.users.remove(body["platformUserId"])
        return httpx.Response(204)


@pytest.fixture
def connector(monkeypatch: pytest.MonkeyPatch) -> Connector:
    connector = Connector()
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(connector.respond),
                                                               **kwargs))
    return connector


def test_link_needs_a_new_account_and_unlink_rechecks_the_approved_id(tmp_path: Path, connector: Connector) -> None:
    relay = RelayLinks(tmp_path, _ENV, {}, launch=True)
    assert relay.direct_blocked("telegram") and not relay.direct_blocked("webhook")
    status = relay.accounts("telegram")
    assert status.managed_by == "connector" and [u.label for u in status.accounts] == ["@user_123"]
    invite = relay.invite("telegram")
    assert invite.command == "/link XYZ-99" and invite.bot_url == "https://t.me/team_bot" and invite.qr
    assert "XYZ-99" not in repr(invite)
    assert relay.poll(invite.invitation).state == "pending"
    connector.state = "inactive"
    assert relay.poll(invite.invitation).state == "inactive"
    connector.users.append("321")
    next_invite = relay.invite("telegram")
    assert relay.poll(next_invite.invitation).state == "inactive"
    third = relay.invite("telegram")
    other = RelayLinks(tmp_path, _ENV, {}, launch=False)
    assert other.poll(third.invitation).state == "expired"
    connector.users.append("456")
    assert relay.poll(third.invitation).state == "linked"
    assert relay.poll(third.invitation).state == "expired"
    connector.users.remove("456")
    with pytest.raises(Fail, match="no longer linked"):
        relay.unlink("telegram", "456")
    assert "unlink" not in connector.calls
    relay.unlink("telegram", "123")
    assert connector.users == ["321"]


def test_portal_and_unavailable_owner_keep_accounts_read_only(tmp_path: Path, connector: Connector) -> None:
    relay = RelayLinks(tmp_path, _ENV, {}, launch=True)
    for owner, expected in (("portal", "portal"), ("unknown", "unknown"), ("future-provider", "unknown")):
        connector.owner = owner
        listing = relay.accounts("telegram")
        assert listing.managed_by == expected and listing.accounts
        assert listing.portal_url == ("https://portal.nousresearch.com/agents" if owner == "portal" else None)
        with pytest.raises(Fail):
            relay.invite("telegram")
        with pytest.raises(Fail):
            relay.unlink("telegram", "123")
    assert "link" not in connector.calls and "unlink" not in connector.calls
    connector.owner = "legacy"
    connector.state = "refused"
    invite = relay.invite("discord")
    assert invite.bot_url == "https://discord.com/users/123"
    assert relay.poll(invite.invitation).state == "refused"
    assert relay.invite("whatsapp").bot_url == "https://wa.me/15550110?text=/link%20XYZ-99"
    assert not relay.invite("slack").bot_url


def test_missing_platform_snapshot_cannot_authorize_changes_or_settle_a_pending_link(
        tmp_path: Path, connector: Connector) -> None:
    relay = RelayLinks(tmp_path, _ENV, {}, launch=True)
    missing: list[list[dict[str, object]]] = [[], [{"platform": "discord", "accounts": []}]]
    for rows in missing:
        connector.statuses = rows
        with pytest.raises(Fail, match="unavailable"):
            relay.invite("telegram")
        with pytest.raises(Fail, match="unavailable"):
            relay.unlink("telegram", "123")
    assert "link" not in connector.calls and "unlink" not in connector.calls

    connector.statuses = None
    invite = relay.invite("telegram")
    connector.state = "inactive"
    connector.statuses = []
    with pytest.raises(Fail, match="unavailable"):
        relay.poll(invite.invitation)
    connector.statuses = None
    assert relay.poll(invite.invitation).state == "inactive"

    connector.users.clear()
    first = relay.invite("telegram")
    connector.users.append("123")
    assert relay.poll(first.invitation).state == "linked"


def test_credential_and_profile_boundaries(tmp_path: Path, connector: Connector) -> None:
    for relay in (
        RelayLinks(tmp_path, _ENV, {}, launch=False),
        RelayLinks(tmp_path, _ENV, {"platforms": {"relay": {"enabled": False}}}, launch=True),
        RelayLinks(tmp_path, {}, {}, launch=True),
    ):
        assert not relay.platforms and not relay.exclusive
        with pytest.raises(Fail):
            relay.accounts("telegram")
    for override in ({"GATEWAY_RELAY_SECRET": ""}, {"GATEWAY_RELAY_URL": "ws://bad.invalid/relay"}):
        with pytest.raises(Fail):
            RelayLinks(tmp_path, _ENV | override, {}, launch=True).accounts("telegram")
    relay = RelayLinks(tmp_path, _ENV | {"GATEWAY_RELAY_ALLOW_DIRECT_PLATFORMS": "yes"}, {}, launch=True)
    assert not relay.direct_blocked("telegram")
    with pytest.raises(Fail):
        relay.invite("unrelated")
    assert connector.calls == []
    connector.denied = True
    with pytest.raises(Fail, match="unavailable"):
        relay.accounts("telegram")
    assert connector.calls == ["link-status"]


def test_direct_adapter_is_suppressed_only_for_the_exclusive_launch_profile(tmp_path: Path) -> None:
    from hermes.gateway.messaging import Messaging
    from hermes.gateway.platforms import SPECS
    from hermes.rpc import messaging as msg

    def load(host: Messaging) -> msg.MessagingChannel:
        return next(c for c in host.channels().channels if c.platform == "telegram")

    default = Messaging(tmp_path, SPECS, _ENV, {}, launch=True)
    row = load(default)
    assert row.relay == "exclusive" and not row.enabled and row.blocked
    assert "cannot relay messages" in row.blocked
    with pytest.raises(Fail, match="Team Gateway"):
        default.update(msg.UpdateChannel("telegram", row.revision, enabled=True))
    with pytest.raises(Fail, match="Team Gateway"):
        default.telegram_start(row.revision)
    other = Messaging(tmp_path, SPECS, _ENV, {}, launch=False)
    assert load(other).relay is None and not load(other).blocked
    with pytest.raises(Fail, match="does not serve"):
        other.relay.accounts("telegram")
    shared = Messaging(tmp_path, SPECS, _ENV | {"GATEWAY_RELAY_ALLOW_DIRECT_PLATFORMS": "true"}, {}, launch=True)
    assert load(shared).relay == "shared" and not load(shared).blocked


@pytest.mark.parametrize("action", ["invite", "unlink"])
def test_handoff_during_owner_check_refuses_the_mutation(
        tmp_path: Path, connector: Connector, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    from tests.integration.test_profile_ownership import _mark

    links = RelayLinks(tmp_path, _ENV, {}, launch=True)
    original = connector.respond

    def respond(request: httpx.Request) -> httpx.Response:
        reply = original(request)
        if request.url.path.endswith("access/list"):
            _mark(tmp_path, "default")
        return reply

    monkeypatch.setattr(connector, "respond", respond)
    with pytest.raises(Fail) as error:
        if action == "invite":
            links.invite("telegram")
        else:
            links.unlink("telegram", "123")
    assert error.value.kind == "conflict"
    assert connector.calls == ["link-status", "access/list"]
    assert connector.users == ["123"]
    with pytest.raises(Fail):
        links.accounts("telegram")
    assert len(connector.calls) == 2


@pytest.mark.parametrize("expiry", [0, False, -1, 10**500, [], "bad"])
def test_invalid_expiry_cannot_mint_an_invitation(
        tmp_path: Path, connector: Connector, monkeypatch: pytest.MonkeyPatch, expiry: object) -> None:
    links = RelayLinks(tmp_path, _ENV, {}, launch=True)
    original = connector.respond

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/link"):
            return httpx.Response(200, json={"code": "XYZ-99", "expiresAt": expiry})
        return original(request)

    monkeypatch.setattr(connector, "respond", respond)
    with pytest.raises(Fail) as error:
        links.invite("telegram")
    assert "XYZ-99" not in str(error.value)


def test_late_link_poll_cannot_resurrect_a_settled_invitation(
        tmp_path: Path, connector: Connector, monkeypatch: pytest.MonkeyPatch) -> None:
    links = RelayLinks(tmp_path, _ENV, {}, launch=True)
    invitation = links.invite("telegram").invitation
    original = connector.respond
    competing = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("link/state") and not competing:
            competing.append("first")
            connector.users.append("456")
            connector.state = "inactive"
            assert links.poll(invitation).state == "linked"
            return httpx.Response(200, json={"state": "pending"})
        return original(request)

    monkeypatch.setattr(connector, "respond", respond)
    assert links.poll(invitation).state == "expired"
    assert competing == ["first"]


def test_handoff_while_rendering_qr_returns_no_new_invitation(
        tmp_path: Path, connector: Connector, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.integration.test_profile_ownership import _mark

    from hermes.gateway import relay_links

    links = RelayLinks(tmp_path, _ENV, {}, launch=True)
    render = relay_links.qr_matrix

    def change_owner(link: str) -> tuple[str, ...]:
        qr = render(link)
        _mark(tmp_path, "default")
        return qr

    monkeypatch.setattr(relay_links, "qr_matrix", change_owner)
    with pytest.raises(Fail) as error:
        links.invite("telegram")
    assert error.value.kind == "conflict"
    assert "XYZ-99" not in str(error.value)
    assert not links._pending
