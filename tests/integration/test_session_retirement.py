"""A delayed retry cannot resurrect deleted history. Unsettled work is never eligible."""

import json
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from hermes.store.admissions import Admissions, Intent, Reused
from hermes.store.catalog import Catalog
from hermes.store.db import Database
from hermes.store.sessions import DeleteRefused, SessionStore, open_state


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    with closing(open_state(tmp_path)) as database:
        database.write(lambda c: c.executescript("""
            INSERT INTO sessions (id, source, started_at, ended_at) VALUES ('auto','cli',1,2),('automatic','cli',1,2);
            INSERT INTO state_meta VALUES ('last_auto_archive','42');
            INSERT INTO gateway_routing VALUES ('', 'sibling', '{"session_id":"automatic"}', 2);
        """))
        yield database


def test_similar_routes_and_clocks_are_not_claims(db: Database) -> None:
    store = SessionStore(db)
    assert store.delete("auto", time.time(), expected=store.deletion_scope("auto"))
    assert db.read(lambda c: c.execute("SELECT entry_json FROM gateway_routing").fetchall()) == [
        ('{"session_id":"automatic"}',)]
    assert db.read(lambda c: c.execute("SELECT value FROM state_meta WHERE key='last_auto_archive'").fetchone()) == (
        "42",)


@pytest.mark.parametrize("status", ["queued", "started", "unknown", "registered", "running", "unknown-worker"])
def test_unsettled_work_keeps_every_row(db: Database, status: str) -> None:
    if status in ("queued", "started", "unknown"):
        db.write(lambda c: c.execute(
            "INSERT INTO session_admissions VALUES (1,'a','r','local','auto','[]','{}','digest','queue',?,NULL,1,1)",
            (status,)))
    else:
        db.write(lambda c: c.execute(
            "INSERT INTO worker_executions VALUES ('w','auto','child',1,1,?,'digest',0)",
            (status.removesuffix("-worker"),)))
    before = db.read(lambda c: list(c.iterdump()))
    with pytest.raises(DeleteRefused):
        Catalog(db).delete("auto")
    assert db.read(lambda c: list(c.iterdump())) == before


@pytest.mark.parametrize("problem", ["collision", "malformed"])
def test_invalid_or_colliding_receipts_cannot_partially_retire(db: Database, problem: str) -> None:
    ledger = Admissions(db)
    admitted, _ = ledger.queue("auto", "r", Intent.QUEUE, {"text": "secret"})
    ledger.finish(admitted.id, "ok")
    key = "gateway.terminal_admission.v1." if problem == "collision" else "gateway.admission.result.v1."
    db.write(lambda c: c.execute("INSERT INTO state_meta VALUES (?,?)", (key + admitted.id, "broken")))
    before = db.read(lambda c: list(c.iterdump()))
    with pytest.raises(DeleteRefused):
        Catalog(db).delete("auto")
    assert db.read(lambda c: list(c.iterdump())) == before


def test_deleted_requests_keep_an_outcome_without_the_prompt(tmp_path: Path, db: Database) -> None:
    ledger = Admissions(db)
    payload = {"text": "private message", "attachments": []}
    admitted, _ = ledger.queue("auto", "retry", Intent.QUEUE, payload)
    ledger.finish(admitted.id, "ok")
    assert Catalog(db).delete("auto")
    with closing(open_state(tmp_path)) as reopened:
        row = reopened.read(lambda c: c.execute("SELECT value FROM state_meta WHERE key=?",
                                                ("gateway.terminal_admission.v1." + admitted.id,)).fetchone())
        assert row and "private message" not in row[0] and json.loads(row[0])["outcome"] == "ok"
        retry, accepted = Admissions(reopened).queue("auto", "retry", Intent.QUEUE, payload)
        assert not accepted and retry.id == admitted.id and retry.outcome == "ok" and not retry.payload
        with pytest.raises(Reused):
            Admissions(reopened).queue("auto", "retry", Intent.QUEUE, {"text": "a different request"})
        with pytest.raises(KeyError):
            Admissions(reopened).queue("auto", "new-request", Intent.QUEUE, payload)


@pytest.mark.parametrize("hidden", [False, True])
def test_bulk_archive_protects_the_title_but_idle_archive_checks_visibility(tmp_path: Path, hidden: bool) -> None:
    from hermes.core.home import Home
    from hermes.store import retention, sweep
    from hermes.store.session_dump import SessionMatch

    (tmp_path / "config.yaml").write_text("sessions:\n  auto_archive: true\n  auto_archive_days: 1\n")
    with closing(open_state(tmp_path)) as database:
        database.write(lambda c: c.execute("INSERT INTO sessions (id, source, title, hidden, started_at, ended_at)"
                                          " VALUES ('bot','cli','Bot Chat',?,1,2)", (int(hidden),)))
        for include_open in (True, False):
            policy = retention.Archive(include_open=include_open)
            assert database.read(lambda c, rule=policy: retention.eligible(c, SessionMatch(), rule)) == ()
    sweep.run_due(Home.at(tmp_path), {}, now=time.time())
    with closing(open_state(tmp_path)) as database:
        assert database.read(lambda c: c.execute(
            "SELECT archived, auto_archived FROM sessions WHERE id='bot'").fetchone()) == (
                int(not hidden), int(not hidden))


def test_rpc_retry_after_a_restart_cannot_resurrect_deleted_history(tmp_path: Path, db: Database) -> None:
    from tests.integration.test_rpc_settings import Client

    queued = Admissions(db)
    item, _ = queued.queue("auto", "retry", Intent.QUEUE, {"text": "hello", "attachments": []})
    queued.finish(item.id, "ok")
    with closing(Client(tmp_path)) as client:
        assert client.ok("sessions.delete", {"session": "auto"})["deleted"]
    with closing(Client(tmp_path)) as client:
        params = {"session": "auto", "text": "hello", "request": "retry", "create": {"source": "desktop"}}
        replay = client.ok("turn.send", params)
        assert replay["duplicate"] and replay["status"] == "done" and replay["turn"] is None
        assert client.fails("turn.send", {**params, "text": "changed"}) == "conflict"
        assert client.fails("turn.send", {**params, "request": "new"}) == "not_found"
    assert Catalog(db).get("auto") is None


@pytest.mark.parametrize("field", ["intent", "seq", "principal_id", "payload_digest"])
def test_damaged_retired_admission_is_never_a_new_prompt(db: Database, field: str) -> None:
    ledger = Admissions(db)
    payload = {"text": "hello", "attachments": []}
    item, _ = ledger.queue("auto", "retry", Intent.QUEUE, payload)
    ledger.finish(item.id, "ok")
    assert Catalog(db).delete("auto")
    db.write(lambda c: c.execute("UPDATE state_meta SET value=json_remove(value,?) WHERE key=?",
                                 ("$." + field, "gateway.terminal_admission.v1." + item.id)))
    with pytest.raises(Reused):
        ledger.queue("auto", "retry", Intent.QUEUE, payload)


@pytest.mark.parametrize("live", [True, False])
def test_sweeps_preserve_the_whole_local_family_and_permanent_derived_fences(db: Database, live: bool) -> None:
    from hermes.store import retention
    from hermes.store.session_dump import SessionMatch

    db.write(lambda c: c.executescript("""
        INSERT INTO state_meta VALUES ('gateway.local_policy.v1:auto',
           '{"request_id":"bot-chat:one","session_id":"auto","lineage":["auto"],"entry":{"session_id":"automatic"}}');
        INSERT INTO sessions (id,source,started_at,ended_at) VALUES ('standalone','cli',1,2);
    """))
    if live:
        Admissions(db).queue("automatic", "pending", Intent.QUEUE, {"text": "new work"})
    match, policy = SessionMatch(), retention.Prune()
    preview = db.read(lambda c: retention.preview(c, match, policy))
    result = db.write(lambda c: retention.apply(c, match, policy, preview.reviewed, time.time()))
    assert set(result.ids) == ({"standalone"} if live else {"standalone", "auto", "automatic"})
    markers = db.read(lambda c: dict(c.execute(
        "SELECT key, json_extract(value, '$.expires') FROM state_meta WHERE key GLOB 'gateway.retired_session.v1.*'")))
    assert markers["gateway.retired_session.v1.standalone"] == 1
    if not live:
        assert markers["gateway.retired_session.v1.auto"] is None
        assert markers["gateway.retired_session.v1.automatic"] is None


@pytest.mark.parametrize("raw", [{"v": True, "reply_ref": 0}, {"v": 1, "reply_ref": 1}, {"v": 1, "raw": "old"}])
def test_a_user_stored_field_cannot_be_mistaken_for_a_compression_reference(db: Database, raw: dict) -> None:
    ledger = Admissions(db)
    item, _ = ledger.queue("auto", "retry", Intent.QUEUE, {"text": "private"})
    ledger.finish(item.id, "ok")
    key = "gateway.admission.result.v1." + item.id
    receipt = {"_stored": raw, "result": {"messages": [{"role": "assistant", "content": None}],
                                            "final_response": "answer"}}
    db.write(lambda c: c.execute("INSERT INTO state_meta VALUES (?,?)", (key, json.dumps(receipt))))
    assert Catalog(db).delete("auto")
    compact = json.loads(db.read(lambda c: c.execute("SELECT value FROM state_meta WHERE key=?", (key,)).fetchone()[0]))
    assert compact["result"] == {"messages": [], "final_response": "answer"}
    assert compact["_stored"] == (raw if "raw" in raw else {"v": 1, "raw": raw})
