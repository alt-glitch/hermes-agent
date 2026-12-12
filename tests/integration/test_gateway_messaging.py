"""A profile's settings and approvals through the same adapter inventory used at boot."""

import json
import os
from dataclasses import asdict
from pathlib import Path

import pytest

from hermes.gateway.messaging import Messaging
from hermes.gateway.pairing import PairingStore
from hermes.gateway.platforms import SPECS
from hermes.rpc import messaging as msg
from hermes.rpc.server import Fail

TOKEN = "12345678:" + "a" * 34


def _start(root: Path) -> Messaging:
    from hermes.core.config.store import ConfigStore

    store = ConfigStore(root)
    return Messaging(root, SPECS, {**os.environ, **store.env().resolve(os.environ)}, store.user())


def _channel(host: Messaging, platform: str = "telegram") -> msg.MessagingChannel:
    return next(c for c in host.channels().channels if c.platform == platform)


def test_platforms_command_follows_the_gateway_owner_and_never_displays_addresses(tmp_path: Path) -> None:
    from queue import Queue

    from hermes.core.home import Home
    from hermes.rpc.assembly import start
    from hermes.rpc.server import Connection

    env = tmp_path / ".env"
    env.write_text(f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_HOME_CHANNEL=hidden-address\n"
                   "TELEGRAM_HOME_CHANNEL_NAME=Work\nDISCORD_BOT_TOKEN=do-not-show\nDISCORD_ENABLED=false\n")
    app = start(Home.at(tmp_path))
    app.services.messaging = Messaging(tmp_path, SPECS, {}, {}, inherited={}, launch=False)
    replies: Queue[str] = Queue()
    socket = Connection(send=replies.put, authenticated_socket=True)

    def ask(index: int, method: str, **params: object) -> dict:
        app.dispatcher.receive(socket, json.dumps({"jsonrpc": "2.0", "id": index,
                                                   "method": method, "params": params}))
        reply = json.loads(replies.get(timeout=5))
        assert reply["id"] == index
        return reply["result"]

    try:
        ask(1, "hello", protocol=1, client="tui")
        text = ask(2, "commands.run", request="read", line="/platforms")["output"]
        assert "✓ Telegram     Enabled → Work" in text
        assert "○ Discord      Not configured (DISCORD_BOT_TOKEN)" in text
        assert all(secret not in text for secret in (TOKEN, "hidden-address", "do-not-show"))
        env.write_text("WHATSAPP_ENABLED=true\n")
        refreshed = ask(3, "commands.run", request="again", line="/platforms list")["output"]
        assert "○ Telegram     Not configured" in refreshed and "✓ WhatsApp     Enabled" in refreshed
        notice = ask(4, "commands.run", request="resume", line="/platforms RESUME telegram")["output"]
        assert "/platforms resume" in notice and "messaging chat" in notice
        assert env.read_text() == "WHATSAPP_ENABLED=true\n"
    finally:
        app.close()


def test_messaging_edits_are_scoped_locked_and_write_only(tmp_path: Path) -> None:
    other = _start(tmp_path)
    root = tmp_path / "profiles" / "work"
    root.mkdir(parents=True)
    (root / "config.yaml").write_text("# preserve\ntelegram:\n  enabled: false\n")
    (root / ".env").write_text("OPENAI_API_KEY=unrelated\n")
    host = _start(root)
    row = _channel(host)
    assert not row.enabled and not row.ready and not row.restart_required
    token = msg.ChannelEdit("TELEGRAM_BOT_TOKEN", TOKEN)
    users = msg.ChannelEdit("TELEGRAM_ALLOWED_USERS", "1,2")
    invalid = ("OPENAI_API_KEY", "PATH", "SLACK_BOT_TOKEN", "TELEGRAM_INVALID")
    for key in invalid:
        with pytest.raises(Fail, match="editable"):
            host.update(msg.UpdateChannel(row.platform, row.revision, edits=(token, msg.ChannelEdit(key, "x"))))
    with pytest.raises(Fail, match="numeric"):
        host.update(msg.UpdateChannel(row.platform, row.revision,
                                     edits=(token, msg.ChannelEdit(users.name, TOKEN))))
    assert (root / ".env").read_text() == "OPENAI_API_KEY=unrelated\n"
    saved = host.update(msg.UpdateChannel(row.platform, row.revision, edits=(token, users)))
    assert saved.configured and saved.ready and not saved.enabled and not saved.restart_required
    assert TOKEN not in json.dumps(asdict(host.channels())) and TOKEN not in repr(token)
    assert next(f for f in saved.fields if f.name == token.name).value is None
    assert next(f for f in saved.fields if f.name == users.name).value == "1,2"
    with pytest.raises(Fail, match="changed"):
        host.update(msg.UpdateChannel(row.platform, row.revision, enabled=True))
    on = host.update(msg.UpdateChannel(row.platform, saved.revision, enabled=True))
    assert on.enabled and on.restart_required
    assert (root / "config.yaml").read_text() == "# preserve\ntelegram:\n  enabled: true\n"
    assert not _channel(other).configured
    after = _start(root)
    row = _channel(after)
    assert row.enabled and row.ready and not row.restart_required
    after.store.set_secret(token.name, TOKEN + "b")
    with pytest.raises(Fail, match="changed"):
        after.update(msg.UpdateChannel(row.platform, row.revision, edits=(msg.ChannelEdit(token.name, None),)))
    assert after.store.env().get(token.name) == TOKEN + "b"
    row = _channel(after)
    removed = after.update(msg.UpdateChannel(row.platform, row.revision,
                                             edits=(msg.ChannelEdit(token.name, None),)))
    assert not removed.ready and removed.restart_required
    assert after.store.env().get(token.name) is None
    assert after.store.env().get("OPENAI_API_KEY") == "unrelated"


def test_deleting_profile_override_reveals_only_the_inherited_environment(tmp_path: Path) -> None:
    key = "TELEGRAM_BOT_TOKEN"
    (tmp_path / ".env").write_text(f"{key}={TOKEN}\n")
    inherited = {key: TOKEN + "a"}
    host = Messaging(tmp_path, SPECS, {key: TOKEN}, {}, inherited=inherited)
    inherited.clear()
    row = _channel(host)
    remove = msg.ChannelEdit(key, None)
    saved = host.update(msg.UpdateChannel(row.platform, row.revision, edits=(remove,)))
    field = next(f for f in saved.fields if f.name == key)
    assert field.source == "environment" and field.value is None
    assert saved.ready and saved.restart_required and saved == _channel(host)
    assert any(target.id == "telegram" for target in host.cron_targets())
    with pytest.raises(Fail, match="inherited"):
        host.update(msg.UpdateChannel(row.platform, saved.revision, edits=(remove,)))
    assert TOKEN not in repr(saved)


def test_pairings_require_listed_request_id_and_never_accept_a_code(tmp_path: Path) -> None:
    host = _start(tmp_path)
    pairing = PairingStore(tmp_path)
    code = pairing.request("telegram", "125", "Alice")
    assert code is not None
    user, = host.pairings().users
    assert user.request_id and code not in repr(user)
    with pytest.raises(Fail):
        host.approve(msg.ApprovePairing("telegram", code))
    with pytest.raises(Fail):
        host.approve(msg.ApprovePairing("../telegram", user.request_id))
    assert not pairing.is_approved("telegram", "125")
    host.approve(msg.ApprovePairing("telegram", user.request_id))
    assert pairing.is_approved("telegram", "125")
    assert host.pairings().users[0].request_id is None
    with pytest.raises(Fail):
        host.approve(msg.ApprovePairing("telegram", user.request_id))
    host.revoke(msg.RevokePairing("telegram", "125"))
    assert not pairing.is_approved("telegram", "125")
    assert not host.pairings().users


def test_telegram_qr_never_returns_credentials_and_applies_only_to_the_reviewed_profile(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.gateway import telegram_setup

    root = tmp_path / "profiles" / "work"
    root.mkdir(parents=True)
    (root / "config.yaml").write_text("# retain\ntelegram:\n  enabled: false\n")
    (root / ".env").write_text("OTHER_KEY=unrelated\n")
    link = "https://t.me/newbot/HermesSetupBot/quiet_bot"
    calls: list[str] = []

    def request(url: str, poll: str = "") -> dict[str, object]:
        if not poll:
            return {"pairing_id": "remote", "poll_token": "private", "deep_link": link,
                    "suggested_username": "quiet_bot", "expires_at": "2099-01-01T00:00:00Z"}
        assert poll == "private" and url.endswith("/pairings/remote")
        calls.append(url)
        if len(calls) == 1:
            return {"status": "waiting"}
        return {"status": "ready", "token": TOKEN, "owner_user_id": 123, "bot_username": "quiet_bot"}

    monkeypatch.setattr(telegram_setup, "_request", request)
    host, other = _start(root), _start(tmp_path)
    invite = host.telegram_start(_channel(host).revision)
    assert invite.link == link and all(len(row) == len(invite.qr) for row in invite.qr)
    assert set("".join(invite.qr)) == {"0", "1"}
    assert "private" not in repr(invite) and invite.pairing != "remote"
    assert other.telegram_poll(invite.pairing).state == "expired"
    assert host.telegram_poll(invite.pairing).state == "waiting"
    apply = msg.TelegramApply(invite.pairing, ("123", "456", "123"))
    with pytest.raises(Fail, match="Finish"):
        host.telegram_apply(apply)
    ready = host.telegram_poll(invite.pairing)
    assert ready == msg.TelegramStatus("ready", "quiet_bot", "123")
    assert host.telegram_poll(invite.pairing) == ready and len(calls) == 2
    for invalid in [(), ("",), ("1,2",), ("user",)]:
        with pytest.raises(Fail, match="numeric"):
            host.telegram_apply(msg.TelegramApply(invite.pairing, invalid))
    assert (root / ".env").read_text() == "OTHER_KEY=unrelated\n"
    saved = host.telegram_apply(apply)
    assert saved.enabled and saved.restart_required
    assert TOKEN not in repr(saved) + repr(ready)
    assert host.store.env().get("TELEGRAM_BOT_TOKEN") == TOKEN
    assert host.store.env().get("TELEGRAM_ALLOWED_USERS") == "123,456"
    assert not _channel(other).configured
    with pytest.raises(Fail, match="expired"):
        host.telegram_apply(apply)
    assert host.telegram_poll(invite.pairing).state == "expired"


def test_telegram_qr_expiry_cancellation_and_stale_editor(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.gateway import telegram_setup

    host = _start(tmp_path)
    answer = {"pairing_id": "claim", "poll_token": "private", "deep_link": "https://unrelated.invalid/",
              "expires_at": "2099-01-01T00:00:00Z"}
    monkeypatch.setattr(telegram_setup, "_request", lambda *_: answer)
    revision = _channel(host).revision
    for link in ("https://unrelated.invalid/", "https://t.me/", "https://t.me/" + "🐈" * 900):
        answer.update(deep_link=link)
        with pytest.raises(Fail, match="incomplete"):
            host.telegram_start(revision)
    answer.update(deep_link="https://t.me/newbot/quiet", poll_token="invalid\nheader")
    with pytest.raises(Fail, match="incomplete"):
        host.telegram_start(revision)
    answer.update(poll_token="private")
    answer.update(deep_link="https://t.me/newbot/quiet", expires_at="2020-01-01T00:00:00Z")
    with pytest.raises(Fail, match="expired"):
        host.telegram_start(revision)
    answer.update(expires_at="2099-01-01T00:00:00Z")
    abandoned = host.telegram_start(revision)
    host.telegram_cancel(abandoned.pairing)
    assert host.telegram_poll(abandoned.pairing).state == "expired"
    claimed = host.telegram_start(revision)
    answer.update(status="claimed")
    assert host.telegram_poll(claimed.pairing).state == "expired"
    invite = host.telegram_start(revision)
    answer.update(status="ready", token=TOKEN)
    assert host.telegram_poll(invite.pairing).state == "ready"
    host.store.set_secret("TELEGRAM_BOT_TOKEN", TOKEN + "b")
    with pytest.raises(Fail, match="changed"):
        host.telegram_apply(msg.TelegramApply(invite.pairing, ("123",)))
    assert host.store.env().get("TELEGRAM_BOT_TOKEN") == TOKEN + "b"
    assert not host.store.env().get("TELEGRAM_ALLOWED_USERS")


def test_replacement_profile_cannot_receive_an_existing_telegram_pairing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.gateway import telegram_setup

    def request(url: str, poll: str = "") -> dict[str, object]:
        if not poll:
            return {"pairing_id": "remote", "poll_token": "private", "expires_at": "2099-01-01T00:00:00Z",
                    "deep_link": "https://t.me/newbot/HermesSetupBot/quiet_bot"}
        return {"status": "ready", "token": TOKEN, "owner_user_id": 123}

    monkeypatch.setattr(telegram_setup, "_request", request)
    profile = tmp_path / "profiles/work"
    profile.mkdir(parents=True)
    host = _start(profile)
    invite = host.telegram_start(_channel(host).revision)
    assert host.telegram_poll(invite.pairing).state == "ready"
    profile.rename(tmp_path / "previous")
    profile.mkdir()
    with pytest.raises(Fail) as problem:
        host.telegram_apply(msg.TelegramApply(invite.pairing, ("123",)))
    assert problem.value.kind == "conflict" and TOKEN not in str(problem.value)
    assert not list(profile.iterdir()) and not (tmp_path / "previous/.env").exists()
