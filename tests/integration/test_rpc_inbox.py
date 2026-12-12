"""A scheduled result keeps its own transcript, identity and read state across clients."""

import json
from contextlib import closing
from pathlib import Path

from hermes.gateway.bots.inbox import file_run
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state
from tests.integration import test_rpc_settings as rpc

home, client = rpc.home, rpc.client


def run(store: SessionStore, key: str, parent: str | None = None) -> None:
    record = SessionRecord(key, "cron", "model", 10 if not parent else 11, None, "default", None,
                           "cron prompt", "[]", "provider", "", parent_session_id=parent)
    store.create(record, MessageRecord("user", "check", 12))
    store.append(key, MessageRecord("assistant", "result", 14))


def test_delivery_at_the_live_tip_and_read_state_survive_restart(home: Path, client: rpc.Client) -> None:
    with closing(open_state(home)) as db:
        store = SessionStore(db)
        run(store, "a")
        store.end("a", "compression", 15)
        run(store, "b", "a")
        run(store, "other")
        assert file_run(db, "a", "job", "Standup", "  A\n result  ", 20) is None
        assert client.ok("inbox.list") == {
            "items": [{"session": "a", "job_id": "job", "job_name": "Standup", "delivered_at": 20,
                       "preview": "A result", "unread": True, "running": True}], "unread_count": 1}
        store.end("b", "cron_complete", 16)
        assert not client.ok("inbox.list")["items"][0]["running"]
        client.ok("session.follow", {"session": None})
        assert client.ok("inbox.read", {"session": "b"}) == {"session": "a", "unread": False}
        assert {"kind": "sessions.changed", "session": "a", "change": "updated"} in client.events
        assert client.fails("inbox.read", {"session": "other"}) == "not_found"
        assert file_run(db, "b", "job", "Standup", "retry", 21) is None
        assert client.ok("inbox.list")["unread_count"] == 0
        other = rpc.Client(home)
        try:
            assert other.ok("inbox.list")["items"][0]["preview"] == "A result"
            assert other.ok("inbox.list")["unread_count"] == 0
            assert other.ok("inbox.read", {"session": "a", "read": False})["unread"]
            assert client.ok("inbox.list")["unread_count"] == 1
        finally:
            other.close()


def test_only_the_recent_window_counts_and_delivery_order_wins(home: Path, client: rpc.Client) -> None:
    with closing(open_state(home)) as db:
        rows = [(f"s{i}", i, json.dumps({"cron_inbox": {"job_id": "j", "delivered_at": 500 - i}}))
                for i in range(205)]
        db.write(lambda conn: conn.executemany(
            "INSERT INTO sessions(id, source, started_at, model_config, last_read_at) VALUES (?, 'cron', ?, ?, 0)",
            [*rows, ("corrupt", 207, "not json")]))
    results = client.ok("inbox.list", {"limit": 3})
    assert [item["session"] for item in results["items"]] == ["s5", "s6", "s7"]
    assert results["unread_count"] == 200
    for limit in (False, 0, 201):
        assert client.fails("inbox.list", {"limit": limit}) == "invalid_params"
    assert client.fails("inbox.read", {"session": "corrupt"}) == "not_found"
