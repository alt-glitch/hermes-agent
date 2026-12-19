"""The Portal meter reads a stored conversation without starting a turn or resuming it."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_rpc_session_actions import ROOT, TIP, _chat
from tests.integration.test_rpc_settings import Client

from hermes.core.home import Home
from hermes.core.ids import session_id
from hermes.rpc import assembly, methods
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.handlers.sessions import context_breakdown
from hermes.rpc.server import Call, Connection
from hermes.store import MessageRecord, SessionRecord, SessionStore, UsageDelta, open_state, sessions
from hermes.store.db import Database


def test_idle_context_separates_measured_occupancy_from_frozen_categories(tmp_path: Path) -> None:
    tools = [{"function": {"name": "read_file"}}, {"function": {"name": "mcp_calendar"}}]
    pin = json.dumps({"tools": tools})
    (tmp_path / "config.yaml").write_text("model:\n  default: private-model\n  context_length: 8000\n")
    with closing(open_state(tmp_path)) as db:
        store = SessionStore(db)
        store.track_usage("meter", ())
        store.create(SessionRecord("meter", "desktop", "private-model", 1, None, "default", None,
                                   "abcd\n\n<available_skills>secret</available_skills>", pin, "custom", ""),
                     MessageRecord("user", "private text", 1))
        store.append("meter", MessageRecord("assistant", "reply", 2), UsageDelta(1, 1990, 10))
        store.end("meter", "done", 3)
    with closing(Client(tmp_path)) as client:
        params = {"session": "meter"}
        report = client.ok("session.context_breakdown", params)
        assert report["context_used"] == 2000 and report["context_max"] == 8000
        assert report["source"] == "provider_usage"
        costs = {row["id"]: row["tokens"] for row in report["categories"]}
        assert set(costs) == {"system_prompt", "skills", "tool_definitions", "mcp", "conversation"}
        assert costs["system_prompt"] == 1
        assert costs["mcp"] == (len(json.dumps(tools[1:])) + 3) // 4
        assert sum(costs.values()) == report["estimated_total"] < 2000
        assert all(text not in json.dumps(report) for text in ("private text", "secret", "mcp_calendar"))
        with closing(open_state(tmp_path)) as db:
            assert db.read(lambda c: c.execute("SELECT ended_at FROM sessions").fetchone()[0]) == 3
            SessionStore(db).append("meter", MessageRecord("user", "later", 4))
        updated = client.ok("session.context_breakdown", params)
        assert updated["context_used"] > 2000 and updated["source"] == "provider_usage_plus_estimate"
        with closing(open_state(tmp_path)) as db:
            db.write(lambda c: c.execute("UPDATE messages SET content='edited' WHERE content='private text'"))
        changed = client.ok("session.context_breakdown", params)
        assert changed["source"] == "local_estimate" and changed["context_used"] == changed["estimated_total"]
    assert not (tmp_path / "skills").exists()


def test_idle_context_follows_compression_without_guessing_an_unknown_window(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
        db.write(lambda c: c.execute("INSERT INTO system_prompts(hash, prompt) VALUES ('pin','broken JSON')"))
        db.write(lambda c: c.execute("UPDATE sessions SET model='private-model', billing_provider='custom',"
                                     " system_prompt='short', tool_names='pin' WHERE id='continued'"))
    with closing(Client(tmp_path)) as client:
        report = client.ok("session.context_breakdown", ROOT)
        assert client.ok("session.context_breakdown", TIP) == report
        costs = {row["id"]: row["tokens"] for row in report["categories"]}
        assert set(costs) == {"system_prompt", "conversation"} and costs["system_prompt"] == 2
        assert report["context_max"] == 0 and report["context_used"] > 0
        assert client.call("session.context_breakdown", {"session": "missing"})["error"]


def test_compaction_between_prompt_and_history_reads_never_mixes_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with closing(open_state(tmp_path)) as writer, closing(assembly.start(Home.at(tmp_path))) as app:
        store = SessionStore(writer)
        store.create(SessionRecord("meter", "desktop", "private-model", 1, None, "default", None,
                                   "tiny", "", "custom", ""), MessageRecord("user", "A" * 5000, 1))
        call = Call(Connection(send=lambda _: None), app.services)
        params = methods.SessionRef(session=session_ref("meter"))
        reader = app.services.catalog.db
        # The writer's connection: reads run on readers of their own (`Database.read`), which cannot write.
        changes = reader.maintain(lambda conn: conn.total_changes)
        before = context_breakdown(call, params)
        read = sessions._messages

        def compact(conn: sqlite3.Connection, key: str) -> tuple[MessageRecord, ...]:
            store.replace_active(key, [MessageRecord("user", "short", 2)], "B" * 8000, "")
            return read(conn, key)

        with monkeypatch.context() as patch:
            patch.setattr(sessions, "_messages", compact)
            during = context_breakdown(call, params)
        after = context_breakdown(call, params)
        assert before != after
        assert during == before
        assert reader.maintain(lambda conn: (conn.total_changes, conn.in_transaction)) == (changes, False)


def test_tip_and_exact_reads_respect_a_callers_read_only_transaction(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as written:
        written.write(_chat)
    # A store over one connection the caller holds in a read-only transaction, as `inspect_history`'s snapshot is.
    with closing(sqlite3.connect(tmp_path / "state.db", isolation_level=None, check_same_thread=False)) as conn:
        db = Database(tmp_path / "state.db", conn)
        store = SessionStore(db)
        db.read(lambda conn: conn.execute("PRAGMA query_only=ON"))
        db.read(lambda conn: conn.execute("BEGIN"))
        try:
            tip = store.load_tip(session_id("original1"))
            assert tip is not None and tip.id == "continued"
            assert store.load("continued") == tip
            original = store.load("original1")
            assert original is not None and original.id == "original1"
            assert db.read(lambda conn: conn.in_transaction)
        finally:
            db.read(lambda conn: conn.rollback())
