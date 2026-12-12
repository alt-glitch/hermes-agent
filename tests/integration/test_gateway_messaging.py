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
