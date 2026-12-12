"""A scheduled result keeps its own transcript, identity and read state across clients."""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration import test_rpc_settings as rpc

from hermes.gateway.bots.inbox import file_run
from hermes.store import inbox
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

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


def test_only_the_renderer_may_continue_a_finished_result(home: Path, client: rpc.Client) -> None:
    with closing(open_state(home)) as db:
        store = SessionStore(db)
        run(store, "a")
        assert file_run(db, "a", "job", "Standup", "a result", 20) is None
        # Stdio plus an asserted launch source is not a renderer connection.
        params = {"session": "a", "request": "r1", "text": "hello", "create": {"source": "desktop"}}
        assert client.fails("turn.send", params) == "conflict"
        store.end("a", "cron_complete", 21)
        assert client.fails("turn.send", params) == "conflict"
        assert client.fails("sessions.rewind", {"session": "a", "through": "m1"}) == "conflict"
        assert inbox.state(db, "a") is inbox.State.FINISHED


def test_first_reply_replaces_pins_and_marks_continued_atomically(home: Path, client: rpc.Client) -> None:
    with closing(open_state(home)) as db:
        store = SessionStore(db)
        run(store, "a")
        store.end("a", "compression", 15)
        run(store, "b", "a")
        assert file_run(db, "a", "job", "Standup", "a result", 20) is None
        client.ok("inbox.read", {"session": "a"})
        record = SessionRecord("b", "desktop", "other", 11, None, "default", None,
                               "interactive prompt", '[{"type":"function"}]', "new", "")
        with pytest.raises(ValueError):
            inbox.adopt(db, record)
        store.end("b", "cron_complete", 21)
        db.write(lambda conn: conn.execute("CREATE TEMP TRIGGER fail BEFORE UPDATE OF source ON sessions "
                                           "BEGIN SELECT RAISE(ABORT, 'stopped'); END"))
        with pytest.raises(sqlite3.IntegrityError, match="stopped"):
            inbox.adopt(db, record)
        unchanged = store.load("b")
        assert unchanged and unchanged.source == "cron" and unchanged.system_prompt == "cron prompt"
        assert inbox.state(db, "b") is inbox.State.FINISHED
        db.write(lambda conn: conn.execute("DROP TRIGGER fail"))
        inbox.adopt(db, record)
        with pytest.raises(ValueError):
            inbox.adopt(db, record)
        saved = store.load("b")
        assert saved and saved.source == "desktop" and saved.system_prompt == record.system_prompt
        assert saved.tool_surface == record.tool_surface and saved.model == "other" and saved.provider == "new"
        assert [m.content for m in saved.messages] == ["check", "result"]
        assert inbox.state(db, "b") is inbox.State.CONTINUED
        store.append("b", MessageRecord("assistant", "more details", time.time() + 1))
        item = client.ok("inbox.list")["items"][0]
        assert item["session"] == "a" and not item["running"] and not item["unread"]
        assert client.ok("inbox.read", {"session": "a", "read": False})["unread"]
        assert client.ok("inbox.list")["unread_count"] == 1
