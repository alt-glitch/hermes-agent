"""The Inbox default, pre-admission fallback and recovery through the real scheduler and live FIFO."""

import json
import threading
from contextlib import closing
from dataclasses import replace
from datetime import UTC
from pathlib import Path

import pytest

from hermes.core.clock import Instant
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.json import JsonValue
from hermes.cron.deliver import Report, Target, resolve
from hermes.cron.host import Config, Work
from hermes.cron.ledger import Execution, Owner, Source, Status
from hermes.cron.record import Job, decode
from hermes.cron.run import Result
from hermes.gateway.bots.inbox import deliver_note
from hermes.rpc import events as ev
from hermes.rpc.host import App, Ended, Host, start
from hermes.rpc.host import Job as Turn
from hermes.rpc.methods import Send
from hermes.rpc.types import RequestId, SessionId
from hermes.store.admissions import Intent, Reused, run_session
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state
from hermes.tools.registry.types import ConversationState, ToolContext
from hermes.tools.scheduling.tool.manage import cronjob_manage


def _create(store: SessionStore, key: str, *, parent: str | None = None, source: str = "desktop",
            cron: tuple[str, str] | None = None) -> None:
    record = SessionRecord(key, source, "model", 10 if not parent else 11, None, "default", None,
                           "prompt", "[]", "provider", "", parent_session_id=parent, cron=cron)
    store.create(record, MessageRecord("user", f"prompt for {key}", 12))


@pytest.fixture
def home(tmp_path: Path) -> Home:
    path = tmp_path / "home"
    path.mkdir()
    with closing(open_state(path)) as db:
        store = SessionStore(db)
        _create(store, "root")
        store.end("root", "compression", 15)
        _create(store, "tip", parent="root")
    return Home.at(path)


def test_default_is_only_for_interactive_non_bot_agent_jobs(home: Home) -> None:
    ctx = ToolContext(home=home, cwd=home.path, environ={}, config=ConfigStore(home.path).load(lookup={}.get),
                      session_id="tip", platform="desktop", state=ConversationState())

    def create(context: ToolContext, **extra: JsonValue) -> dict:
        result = json.loads(cronjob_manage({"action": "create", "schedule": "every 5m", "prompt": "check", **extra},
                                           context))
        assert result["success"], result
        return json.loads((home.path / "cron/jobs.json").read_text())["jobs"][-1]

    for platform in ("desktop", "web"):
        for target in (None, "origin"):
            job = create(replace(ctx, platform=platform), deliver=target)
            assert job["deliver"] == "inbox"
            assert job["origin"] == {"platform": "local", "chat_id": "root"}
    assert create(ctx, deliver="local")["deliver"] == "local"
    assert create(ctx, deliver="origin,all")["deliver"] == "origin,all"
    assert create(replace(ctx, async_delivery=False))["deliver"] == "local"
    for platform in ("cli", "tui"):
        assert create(replace(ctx, platform=platform))["deliver"] == "origin"
    (home.path / "scripts").mkdir()
    (home.path / "scripts/check.sh").write_text("echo check")
    assert create(ctx, no_agent=True, script="check.sh")["deliver"] == "origin"
    with closing(open_state(home.path)) as db:
        db.write(lambda conn: conn.execute("UPDATE sessions SET title = 'Bot Chat' WHERE id = 'root'"))
    assert create(ctx)["deliver"] == "origin"
    assert create(ctx, deliver="inbox")["deliver"] == "inbox"


def _job() -> Job:
    job = decode(0, {"id": "job", "schedule": {"kind": "interval", "minutes": 5}, "deliver": "inbox",
                     "prompt": "check", "origin": {"platform": "local", "chat_id": "root"}}, UTC)
    assert isinstance(job, Job)
    return job


def test_a_failure_without_a_run_returns_to_the_origin_once_and_never_to_an_unrelated_home() -> None:
    homes = {"telegram": Target("telegram", "somewhere")}
    job = _job()
    assert resolve(job, homes) == ([Target("inbox", "")], [])
    assert resolve(replace(job, failure_deliver=("inbox", "origin")), homes, for_failure=True,
                   missing_run=True) == ([Target("local", "root")], [])
    targets, skipped = resolve(replace(job, origin=None), homes, for_failure=True, missing_run=True)
    assert not targets and skipped


def test_recovered_delivery_still_identifies_its_own_run(home: Home) -> None:
    job, now = _job(), Instant.now()
    row = Execution("exec", job.id, Source.TICK, Owner("owner", 1, 1), Status.COMPLETED, now, now, now,
                    None, None, now, now)

    def turn(job, message, env, lost):
        with closing(open_state(home.path)) as db:
            store = SessionStore(db)
            for key, execution in [("a", env["HERMES_CRON_EXECUTION_ID"]), ("b", "later")]:
                _create(store, key, source="cron", cron=(job.id, execution))
                store.end(key, "cron_complete", 16)
            assert run_session(db, job.id, "later") == "b"
        return Result("original digest", session="a")

    work = Work(home, {}, Config(UTC), None, turn)
    assert work.run(job, row, threading.Event()).result.ok
    recovered = work.recover(job, row)
    assert recovered and recovered.result.session == "a" and recovered.result.text == "original digest"


def _notify(app: App) -> None:
    report = Report("job", "check", "execution", None, "could not start", failure=True)
    deliver_note(app, "root", report)


def test_a_local_notice_follows_the_running_turn_and_survives_retry_and_restart(home: Home) -> None:
    entered, release = threading.Event(), threading.Event()
    events: list[ev.Event] = []
    requests: list[str] = []

    class Engine:
        def run(self, job: Turn, host: Host) -> Ended:
            requests.append(job.request)
            entered.set()
            release.wait(5)
            SessionStore(app.services.state).append("tip", MessageRecord("assistant", "finished", 20))
            return Ended("answered")

    app = start(home, engine=Engine(), observer=lambda _, _seq, event: events.append(event))
    try:
        live = app.services.live
        key = SessionId("root")
        live.send(Send(session=key, request=RequestId("turn"), text="hi"), lambda _: True)
        assert entered.wait(5)
        _notify(app)
        _notify(app)
        assert len(live.ledger.queued()) == 1
        assert not any(isinstance(event, ev.MessageCommitted) for event in events)
        release.set()
        live.join(5)
        assert requests == ["turn"]
        assert len([event for event in events if isinstance(event, ev.MessageCommitted)]) == 1
        assert not live.ledger.queued()
        # Process loss immediately after admitting a second result.
        live.ledger.queue(key, "queued", Intent.QUEUE, {"note": True, "text": "later", "diagnostic": False})
    finally:
        release.set()
        app.close()

    again = start(home)
    try:
        _notify(again)
        saved = SessionStore(again.services.state).messages("tip")
        assert [row.content for row in saved] == ["prompt for tip", "finished", "could not start", "later"]
        assert saved[-2].display_kind == "internal_notification"
        assert (saved[-2].display_metadata or {})["notification_category"] == "diagnostic"
        assert not again.services.live.ledger.queued()
        with pytest.raises(Reused):
            again.services.live.note(key, RequestId("queued"), "different", diagnostic=False)
    finally:
        again.close()


@pytest.mark.parametrize("before", [True, False])
def test_cancel_fences_the_named_attempt_without_sending_or_increasing_failures(home: Home, before: bool) -> None:
    from hermes.cron.ledger import Delivery
    from hermes.cron.scheduler import Fire, Outcome, Scheduler, this_process
    from hermes.store.cron import open_executions
    from hermes.tools.scheduling import cancellation
    from hermes.tools.scheduling.jobs import Store

    now = Instant.now()
    store = Store(home, lambda: now.at(UTC))
    path = home.path / "cron" / "jobs.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"jobs": [{"id": "job", "prompt": "check", "deliver": "inbox", "failure_streak": 2,
                                          "schedule": {"kind": "interval", "minutes": 5}}]}))
    owner = this_process()
    sent = []

    def deliver(job, outcome):
        sent.append(outcome.result.text)
        return Delivery.DELIVERED, ()

    def run(job, row, lost):
        assert not before
        cancellation.request_cancel(store.cron_dir, row, "stop requested")
        assert lost.wait(4)
        return Outcome(Result("ignored"))

    with closing(open_executions(home.path)) as ledger:
        scheduler = Scheduler(store, ledger, owner, UTC)
        job = _job()
        row = ledger.claim(job.id, None, Source.MANUAL, owner, now, lambda *_: False).execution
        if before:
            cancellation.request_cancel(store.cron_dir, row, "stop requested")
            cancellation.request_cancel(store.cron_dir, row, "another")
        assert scheduler.execute(Fire(job, row), run, deliver) is None
        cancelled = ledger.get(row.id)
        assert cancelled and cancelled.status == Status.CANCELLED and cancelled.error == "stop requested"
        assert cancellation.reason(store.cron_dir, row) is None
        assert sent == []
        stored = json.loads(path.read_text())["jobs"][0]
        assert stored["last_status"] == "cancelled" and stored["failure_streak"] == 2
        # A late Stop racing a completed run can never reach a later attempt.
        cancellation.request_cancel(store.cron_dir, row, "late")
        next_row = ledger.claim(job.id, None, Source.MANUAL, owner, now, lambda *_: False).execution
        scheduler.execute(Fire(job, next_row), lambda *_: Outcome(Result("next")), deliver)
        assert sent == ["next"]
