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


def test_edit_job_model_and_missed_run_policy(home: Path, client: rpc.Client) -> None:
    import hashlib
    import json

    def revision() -> str:
        saved = json.loads((home / "cron/jobs.json").read_text())["jobs"][0]
        data = json.dumps(saved, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(data.encode()).hexdigest()

    args = {"name": "Brief", "schedule": "every 5m", "prompt": "check"}
    model = {"provider": "custom", "model": "pinned"}
    job = client.ok("cron.save", {"id": None, **args, "model": model, "catch_up": "skip"})
    ref = {"id": job["id"]}
    defaults = {**ref, "script": None, "script_only": False, "last_error": None, "cancelled": False,
                "completed": False, "spent": False, "delivery_error": False, "run_limit": None, "remember": False,
                "queued_at": None, "last_run_silent": None}
    expected = {**defaults, "model": model, "catch_up": False}
    initial = revision()
    assert client.ok("cron.list")["options"] == [{**expected, "revision": initial}]
    client.ok("cron.save", {**ref, **args, "enabled": False})
    assert revision() != initial
    assert client.ok("cron.list")["options"] == [{**expected, "revision": revision()}]
    client.ok("cron.save", {**ref, **args, "catch_up": "default", "reset_model": True})
    assert client.ok("cron.list")["options"] == [{**defaults, "model": None, "catch_up": None, "revision": revision()}]


def test_history_includes_legacy_sessions_and_stop_cannot_follow_a_rerun(home: Path, client: rpc.Client) -> None:
    from hermes.core.clock import Instant
    from hermes.core.ids import JobId
    from hermes.cron.scheduler import this_process
    from hermes.store.cron import Status, open_executions
    from hermes.tools.scheduling import cancellation

    ref = {"id": "brief"}
    key = JobId("brief")
    legacy = "cron_brief_20240101_120000"
    with closing(open_state(home)) as db, closing(open_executions(home)) as ledger:
        store = SessionStore(db)
        run(store, legacy)
        store.end(legacy, "cron_complete", 16)
        run(store, "cron_brief_other_20240101_120000")
        row = ledger.claim(key, None, "direct", this_process(), Instant.now(), lambda *_: False).execution
        assert ledger.start(row.id, Instant.now())
        record = SessionRecord("current", "cron", "model", time.time(), None, "default", None,
                               "cron prompt", "[]", "provider", "", cron=(key, row.id))
        store.create(record, MessageRecord("user", "check", time.time()))
        history = client.ok("cron.history", ref)["runs"]
        assert [item["session"] for item in history] == ["current", legacy]
        assert history[0]["status"] == "running" and history[0]["execution"] == row.id
        assert client.ok("cron.list")["live"] == history[:1]
        assert client.fails("cron.cancel", {"id": "other", "execution": row.id}) == "not_found"
        assert cancellation.reason(home / "cron", row) is None
        assert ledger.finish(row.id, Status.COMPLETED, None, "delivered", Instant.now())
        store.end("current", "cron_complete", time.time())
        retry = ledger.claim(key, None, "direct", this_process(), Instant.now(), lambda *_: False).execution
        assert not client.ok("cron.cancel", {**ref, "execution": row.id})["requested"]
        assert cancellation.reason(home / "cron", retry) is None
        assert client.ok("cron.cancel", {**ref, "execution": retry.id})["requested"]
        assert cancellation.reason(home / "cron", retry) == "Stopped from the Desktop"
        latest = client.ok("cron.history", {**ref, "limit": 2})["runs"]
        assert len(latest) == 2 and latest[0]["stopping"] and latest[1]["status"] == "completed"
        assert client.fails("cron.history", {**ref, "limit": 101}) == "invalid_params"


def test_destinations_show_only_available_names_and_editor_preserves_script_sessions(home: Path,
                                                                                    client: rpc.Client) -> None:
    from hermes.gateway.messaging import Messaging
    from hermes.gateway.platforms import SPECS
    from hermes.rpc.cron_types import CronTarget

    targets = {target["id"] for target in client.ok("cron.targets")["targets"]}
    assert {"local", "inbox", "bot-chat:default"} <= targets
    specs = tuple(spec for spec in SPECS if spec.name in {"telegram", "slack", "discord"})
    (home / ".env").write_text("TELEGRAM_BOT_TOKEN=secret\nTELEGRAM_HOME_CHANNEL=private\nSLACK_BOT_TOKEN=token\n")
    (home / "config.yaml").write_text("discord:\n  enabled: false\n")
    assert Messaging(home, specs, {}, {}).cron_targets() == (
        CronTarget(id="telegram", name="Telegram", home_target_set=True),
        CronTarget(id="slack", name="Slack", home_target_set=False),
    )
    args = {"name": "Brief", "schedule": "every 5m", "prompt": "check"}
    job = client.ok("cron.save", {"id": None, **args})
    path = home / "cron/jobs.json"
    data = json.loads(path.read_text())
    data["jobs"][0].update({"no_agent": True, "script": "brief.py", "prompt": "", "deliver": "local,room:blue"})
    path.write_text(json.dumps(data))
    listing = client.ok("cron.list")
    assert listing["options"][0]["script_only"] and listing["options"][0]["script"] == "brief.py"
    update = {"name": "Summary", "schedule": "every 5m", "prompt": "", "id": job["id"]}
    assert client.fails("cron.save", {**update, "deliver": "local,inbox"}) == "invalid_params"
    client.ok("cron.save", {**update, "deliver": "local,room:blue"})
    saved = json.loads(path.read_text())["jobs"][0]
    assert saved["name"] == "Summary" and saved["no_agent"] and saved["script"] == "brief.py"
    assert saved["deliver"] == "local,room:blue"


def test_mixed_history_matches_each_document_to_only_its_run(home: Path, client: rpc.Client) -> None:
    from hermes.core.clock import Instant
    from hermes.core.ids import JobId
    from hermes.cron.scheduler import this_process
    from hermes.store.cron import Status, open_executions

    docs = home / "cron/output/brief"
    docs.mkdir(parents=True)
    jobs = [{"id": "brief", "timezone": "America/New_York"},
            {"id": "pruned", "last_run_at": "2025-03-03T18:00:00+00:00", "last_status": "ok"}]
    (home / "cron/jobs.json").write_text(json.dumps({"jobs": jobs}))
    (docs / "2025-03-03_12-00-00.md").write_text("# Run\n---\nA script result.\n")
    (docs / "2025-03-03_13-00-00.md").write_text("An agent result.")
    (docs / "2025-03-03_14-00-00.md").write_text("An older script fire without an execution row.")
    (docs / "2025-03-03_15-00-00.md").symlink_to(home / "cron/jobs.json")
    with closing(open_state(home)) as db, closing(open_executions(home)) as ledger:
        store = SessionStore(db)
        for index, stamp in enumerate((1741021200, 1741024800)):
            at = Instant(stamp + 0.8)
            row = ledger.claim(JobId("brief"), None, "direct", this_process(), at, lambda *_: False).execution
            assert ledger.start(row.id, at)
            assert ledger.finish(row.id, Status.COMPLETED, None, "delivered", Instant(stamp + 10))
            if index:
                record = SessionRecord("second", "cron", "model", stamp + 1, None, "default", None,
                                       "cron prompt", "[]", "provider", "", cron=("brief", row.id))
                store.create(record, MessageRecord("user", "check", stamp + 1))
                store.end("second", "cron_complete", stamp + 9)
    rows = client.ok("cron.history", {"id": "brief"})["runs"]
    assert len(rows) == 3
    assert rows[0]["preview"].startswith("An older script") and rows[0]["status"] == "unknown"
    assert rows[1]["session"] == "second" and rows[1]["status"] == "completed"
    assert rows[2]["preview"] == "A script result." and rows[2]["status"] == "completed"
    assert client.ok("cron.history", {"id": "pruned"})["runs"][0]["status"] == "completed"
    assert client.fails("cron.history", {"id": "../secret"}) == "invalid_params"


def test_repeat_limit_and_remember_keep_progress_and_other_inputs(home: Path, client: rpc.Client) -> None:
    import json

    args = {"name": "Receipts", "schedule": "0 10 * * 1", "prompt": "check"}
    original = client.ok("cron.save", {"id": None, **args, "run_limit": 8, "remember": True})
    key = original["id"]
    first = client.ok("cron.list")["options"][0]
    assert first["run_limit"] == 8 and first["remember"]
    created = client.ok("cron.save", {"id": None, **args, "name": "Earlier job"})
    path = home / "cron/jobs.json"
    state = json.loads(path.read_text())
    state["jobs"][0]["repeat"]["completed"] = 3
    state["jobs"][0]["context_from"].append(created["id"])
    path.write_text(json.dumps(state))
    client.ok("cron.save", {"id": key, **args, "run_limit": 0, "remember": False})
    stored = json.loads(path.read_text())["jobs"][0]
    assert stored["repeat"] == {"completed": 3, "times": None}
    assert stored["context_from"] == [created["id"]]
    client.ok("cron.save", {"id": key, **args, "name": "Monthly receipts"})
    assert json.loads(path.read_text())["jobs"][0]["context_from"] == [created["id"]]
    assert client.fails("cron.save", {"id": key, **args, "run_limit": -3}) == "invalid_params"


def test_routine_listing_uses_registered_owners_without_opening_or_upgrading_their_homes(
        home: Path, client: rpc.Client) -> None:
    from hermes.core.clock import Instant
    from hermes.core.ids import JobId
    from hermes.cron.scheduler import this_process
    from hermes.store.cron import open_executions

    owner = {"name": "work"}
    client.ok("profiles.create", owner)
    work = home / "profiles" / "work"
    for root in (home, work):
        (root / "cron").mkdir(exist_ok=True)
        (root / "cron/jobs.json").write_text(json.dumps({"jobs": [{"id": "same", "name": root.name}]}))
    assert client.ok("cron.profile", owner)["jobs"][0]["name"] == "work"
    assert client.ok("cron.list")["jobs"][0]["name"] == "home"
    assert not (work / "state.db").exists()
    db = work / "cron/executions.db"
    assert not db.exists()
    with closing(open_executions(work)) as ledger:
        row = ledger.claim(JobId("same"), None, "direct", this_process(), Instant.now(), lambda *_: False).execution
        assert ledger.start(row.id, Instant.now())
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("ALTER TABLE executions DROP COLUMN progress_at")
    original = db.read_bytes()
    live = client.ok("cron.profile", owner)["live"]
    assert len(live) == 1 and live[0]["execution"] == row.id and live[0]["status"] == "running"
    assert db.read_bytes() == original
    assert not (work / "backups/cron").exists()
    assert not (work / "state.db").exists()
    assert client.fails("cron.profile", {"name": "../other"}) == "invalid_params"
    assert client.fails("cron.profile", {"name": "missing"}) == "not_found"
    (work / "cron/jobs.json").write_text("[")
    assert client.fails("cron.profile", owner) == "internal"
    assert client.ok("cron.list")["jobs"][0]["name"] == "home"


def test_rejected_resume_cannot_partially_publish_an_edit(home: Path, client: rpc.Client) -> None:
    path = home / "cron/jobs.json"
    path.parent.mkdir(exist_ok=True)
    plan = "2020-02-03T10:00:00+00:00"
    job = {"id": "report", "name": "Report", "prompt": "before", "state": "paused", "enabled": False,
           "schedule": {"kind": "once", "run_at": plan, "display": plan}, "next_run_at": plan}
    path.write_text(json.dumps({"jobs": [job]}))
    before = path.read_bytes()
    request = {"id": "report", "name": "Report", "prompt": "after", "enabled": True, "schedule": plan}
    refusal = client.call("cron.save", request)["error"]
    assert refusal["data"]["kind"] == "invalid_params"
    assert "past" in refusal["message"]
    assert json.loads(path.read_text())["jobs"][0]["prompt"] == "before"
    assert path.read_bytes() == before


def test_two_editors_cannot_overwrite_a_newer_schedule(home: Path, client: rpc.Client) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    args = {"name": "Digest", "schedule": "every 5m", "prompt": "check"}
    saved = client.ok("cron.save", {"id": None, **args})
    ref = {"id": saved["id"], "revision": client.ok("cron.list")["options"][0]["revision"]}
    gate = Barrier(2)

    def edit(owner: rpc.Client, schedule: str) -> str:
        gate.wait(timeout=10)
        reply = owner.call("cron.save", {**args, **ref, "schedule": schedule})
        return "saved" if "result" in reply else reply["error"]["data"]["kind"]

    with closing(rpc.Client(home)) as other, ThreadPoolExecutor(2) as pool:
        first = pool.submit(edit, client, "every 10m")
        second = pool.submit(edit, other, "every 15m")
        assert sorted((first.result(), second.result())) == ["conflict", "saved"]
    path = home / "cron/jobs.json"
    latest = path.read_bytes()
    assert json.loads(latest)["jobs"][0]["schedule"]["minutes"] in (10, 15)
    assert client.fails("cron.save", {**args, **ref, "enabled": False}) == "conflict"
    assert client.fails("cron.run", ref) == "conflict"
    assert client.fails("cron.delete", ref) == "conflict"
    assert path.read_bytes() == latest
    refreshed = client.ok("cron.list")["options"][0]["revision"]
    assert refreshed != ref["revision"]
    assert client.ok("cron.delete", {**ref, "revision": refreshed})["deleted"]


def test_resume_and_run_requires_explicit_consent_and_a_live_scheduler(home: Path, client: rpc.Client) -> None:
    import os

    job = client.ok("cron.save", {"id": None, "name": "Report", "schedule": "every 5m", "prompt": "check",
                                  "enabled": False})
    ref = {"id": job["id"], "revision": client.ok("cron.list")["options"][0]["revision"]}
    path = home / "cron/jobs.json"
    before = path.read_bytes()
    assert client.fails("cron.run", ref) == "conflict"
    assert client.fails("cron.run", {**ref, "resume": True}) == "unsupported"
    assert path.read_bytes() == before

    (home / "cron/ticker_heartbeat").write_text(f"{time.time()} {os.getpid()}")
    assert client.fails("cron.run", {**ref, "resume": False}) == "conflict"
    assert client.ok("cron.run", {**ref, "resume": True}) == {"session": None}
    saved = json.loads(path.read_bytes())["jobs"][0]
    assert saved["enabled"] and saved["state"] == "scheduled"
    assert saved["paused_at"] is None and saved["paused_reason"] is None
    assert saved["manual_run_at"] and saved["manual_run_at"] == saved["next_run_at"]
    assert saved["manual_run_restore_at"] > saved["manual_run_at"]
    assert client.fails("cron.run", {**ref, "resume": True}) == "conflict"


def test_resume_and_run_keeps_the_future_slot_and_refuses_an_existing_run(home: Path, client: rpc.Client) -> None:
    import datetime as dt
    import os

    from hermes.core.clock import Instant
    from hermes.core.ids import JobId
    from hermes.cron.scheduler import this_process
    from hermes.store.cron import Status, open_executions

    path = home / "cron/jobs.json"
    path.parent.mkdir(exist_ok=True)
    (home / "cron/ticker_heartbeat").write_text(f"{time.time()} {os.getpid()}")
    now = dt.datetime.now(dt.UTC)
    future = (now + dt.timedelta(hours=1)).isoformat()
    job = {"id": "report", "name": "Report", "prompt": "check", "state": "paused", "enabled": False,
           "schedule": {"kind": "interval", "minutes": 120}, "next_run_at": future,
           "repeat": {"times": 4, "completed": 2}, "paused_reason": "Review before use"}
    request = {"id": "report", "resume": True}
    for change in ({"state": "completed"}, {"fire_claim": {"at": now.isoformat()}}):
        path.write_text(json.dumps({"jobs": [{**job, **change}]}))
        before = path.read_bytes()
        assert client.fails("cron.run", request) == "conflict"
        assert path.read_bytes() == before

    path.write_text(json.dumps({"jobs": [job]}))
    before = path.read_bytes()
    with closing(open_executions(home)) as ledger:
        row = ledger.claim(JobId("report"), None, "direct", this_process(), Instant.now(), lambda *_: False).execution
        assert ledger.start(row.id, Instant.now())
        assert client.fails("cron.run", request) == "conflict"
        assert path.read_bytes() == before
        assert ledger.finish(row.id, Status.COMPLETED, None, "delivered", Instant.now())
    client.ok("cron.run", request)
    saved = json.loads(path.read_bytes())["jobs"][0]
    assert saved["manual_run_restore_at"] == future
    assert saved["repeat"] == job["repeat"]


def test_cron_listing_distinguishes_delivery_from_execution_failure(home: Path, client: rpc.Client) -> None:
    job = {"name": "Brief", "schedule": "every 5m", "prompt": "check", "enabled": True}
    path = home / "cron/jobs.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"jobs": [
        dict(job, id="undelivered", last_status="delivery_failed"),
        dict(job, id="execution", last_status="error", last_error="Report missing"),
        dict(job, id="legacy", last_status="ok", last_delivery_error="Unknown room"),
    ]}))
    listing = client.ok("cron.list")
    options = {row["id"]: row for row in listing["options"]}
    assert options["undelivered"]["delivery_error"] and not options["undelivered"]["last_error"]
    assert options["legacy"]["delivery_error"] and not options["legacy"]["last_error"]
    assert options["execution"]["last_error"] == "Report missing" and not options["execution"]["delivery_error"]


def test_routine_silence_survives_profile_snapshots_without_guessing(home: Path, client: rpc.Client) -> None:
    rows = [{"id": "report", "last_run_silent": False}, {"id": "quiet", "last_run_silent": True},
            {"id": "unknown"}, {"id": "malformed", "last_run_silent": 0}]
    (home / "cron").mkdir(exist_ok=True)
    (home / "cron/jobs.json").write_text(json.dumps({"jobs": rows}))
    for snapshot in (client.ok("cron.list"), client.ok("cron.profile", {"name": "default"})):
        assert [option["last_run_silent"] for option in snapshot["options"]] == [False, True, None, None]
