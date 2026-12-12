"""A hand-edited `jobs.json` never stops the scheduler: any JSON value in any field of one job leaves
every other job firing, and the edited job either runs or is reported unreadable with why (CRON-4).

`cron/jobs.json` is a file users and other tools edit by hand. `main`'s history and this rewrite's
own types round found the same class three times: a non-object `repeat` crashed the scheduler's
bookkeeping, a non-object `origin` crashed delivery, a lone number as `context_from` crashed a list
reader. The property replaces one field (or a sub-field of `schedule`, `repeat` or `origin`, or the
whole entry) of one job among healthy ones with a generated JSON value, then runs a scheduler pass
and every claimed run through the real runner and deliverer (`hermes.cron.host.Work`, fake turn and
fake courier), and checks:

- nothing raises, anywhere from reading the file to recording the delivery;
- every healthy job ran exactly once and completed;
- the edited job ran, or is reported unreadable naming the field that made it so, and is shown by
  `hermes cron list`'s reader.
"""
import json
import math
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.clock import Instant
from hermes.core.home import Home
from hermes.cron import run as turns
from hermes.cron.deliver import Sent, Target
from hermes.cron.host import Config, Work
from hermes.cron.ledger import Owner, Status
from hermes.cron.record import decode_all
from hermes.cron.scheduler import Scheduler, Settings
from hermes.store.cron import open_executions
from hermes.tools.scheduling import jobs as jobfile

ZONE = ZoneInfo("Europe/Berlin")
NOW = Instant(datetime(2026, 12, 11, 9, 0, tzinfo=UTC).timestamp())
# fsync dominates each example on this host; a RAM disk keeps 300 examples under a minute.
TMP = Path("/dev/shm") if Path("/dev/shm").is_dir() else None

# Every key `main` writes on a job (`_refs/tmp/cron/survey-formats.md`), plus the sub-fields people edit.
FIELDS = [
    "id", "name", "prompt", "skills", "skill", "model", "provider", "base_url", "script", "no_agent",
    "monitor_script", "monitor_url", "monitor_state", "context_from", "schedule", "schedule_display", "repeat",
    "enabled", "state", "paused_at", "paused_reason", "created_at", "next_run_at", "last_run_at", "last_status",
    "last_error", "deliver", "failure_deliver", "origin", "workdir", "enabled_toolsets", "reasoning_effort",
    "timezone", "grace_minutes", "catch_up", "wrap_response", "attach_to_session", "failure_streak",
    "last_failure", "manual_run_at", "manual_run_restore_at", "manual_run_prompt", "inactivity_timeout_seconds",
    "profile", "last_dispatch", "fire_claim", "canonical_completions", "last_delivery_error", "model_snapshot",
    "schedule.kind", "schedule.expr", "schedule.minutes", "schedule.run_at", "schedule.display",
    "repeat.times", "repeat.completed", "origin.platform", "origin.chat_id", "origin.thread_id",
    # what round 2 reads: the re-run ladder, the quota hold, the monitor's hash, the script's interpreter
    "unreachable_retry", "unreachable_retry.at", "unreachable_retry.attempt", "unreachable_retry.cause",
    "quota_hold_until", "monitor_state", "monitor_state.last_output_hash", "interpreter",
]

scalars = (st.none() | st.booleans() | st.integers(-(2**70), 2**70)
           | st.floats(allow_nan=True, allow_infinity=True)
           | st.text(max_size=12) | st.sampled_from(["", " ", "self", "origin", "telegram", "telegram:", ":",
                                                     "0 9 * * *", "every 5m", "2026-12-11T09:00:00", "nan"]))
json_values = st.recursive(scalars, lambda inner: st.lists(inner, max_size=3)
                           | st.dictionaries(st.text(max_size=8), inner, max_size=3), max_leaves=8)
DELETED = object()


def _job(job_id: str, **extra: object) -> dict:
    return {"id": job_id, "name": job_id, "prompt": "check the thing", "skills": [], "skill": None,
            "model": None, "provider": None, "base_url": None, "script": None, "no_agent": False,
            "context_from": None, "schedule": {"kind": "interval", "minutes": 5, "display": "every 5m"},
            "schedule_display": "every 5m", "repeat": {"times": None, "completed": 0}, "enabled": True,
            "state": "scheduled", "paused_at": None, "created_at": (NOW - 3600.0).isoformat(ZONE),
            "next_run_at": (NOW - 10.0).isoformat(ZONE), "deliver": "telegram",
            "origin": {"platform": "telegram", "chat_id": "42", "thread_id": None}, "workdir": None,
            "enabled_toolsets": None, **extra}


def _edit(record: dict, field: str, value: object) -> object:
    if field == "*":
        return value
    edited = dict(record)
    head, _, sub = field.partition(".")
    if sub:
        inner = dict(edited[head]) if isinstance(edited.get(head), dict) else {}
        if value is DELETED:
            inner.pop(sub, None)
        else:
            inner[sub] = value
        edited[head] = inner
    elif value is DELETED:
        edited.pop(head, None)
    else:
        edited[head] = value
    return edited


class Courier:
    def __init__(self) -> None:
        self.sent: list[tuple[Target, str]] = []

    def homes(self):
        return {"telegram": Target("telegram", "home")}

    def send(self, target: Target, text: str, report: object = None) -> Sent:
        self.sent.append((target, text))
        return Sent(True)


CALLED: list[str] = []   # the jobs the model was called for, in this example


def _turn(job, message, environ, lost) -> turns.Result:
    CALLED.append(job.id)
    return turns.Result(f"report for {job.id}")


def _pass(directory: Path) -> tuple[Scheduler, list]:
    home = Home.at(directory)
    config = Config(ZONE)
    sched = Scheduler(jobfile.Store(home, lambda: NOW.at(ZONE)), open_executions(directory),
                      Owner("me", 1, 1), ZONE, Settings(beat_every=3600.0), clock=lambda: NOW)
    work = Work(home, {}, config, Courier(), _turn)
    fires, _ = sched.tick(NOW)
    for fire in fires:
        sched.execute(fire, work.run, work.deliver)
    return sched, fires


# What each field the scheduler reads may hold; any other value must be named in `problems` if the
# job still runs (an independent statement of `main`'s stored types, not the parser's code).
TEXT, FLAG, NAMES, COUNT, OBJECT = (str,), (bool,), (str, list), (int,), (dict,)
EXPECTED = {
    **dict.fromkeys(["name", "prompt", "model", "provider", "base_url", "script", "monitor_script", "monitor_url",
                     "workdir", "reasoning_effort", "timezone", "manual_run_at", "manual_run_prompt", "paused_at",
                     "state", "created_at", "next_run_at", "schedule_display", "origin.platform"], TEXT),
    **dict.fromkeys(["no_agent", "enabled", "catch_up", "wrap_response"], FLAG),
    **dict.fromkeys(["skills", "context_from", "deliver", "failure_deliver", "enabled_toolsets"], NAMES),
    **dict.fromkeys(["grace_minutes", "failure_streak", "repeat.times", "repeat.completed"], COUNT),
    **dict.fromkeys(["origin", "repeat", "unreachable_retry", "monitor_state"], OBJECT),
    **dict.fromkeys(["quota_hold_until", "interpreter", "unreachable_retry.at", "unreachable_retry.cause",
                     "monitor_state.last_output_hash"], TEXT),
    "unreachable_retry.attempt": COUNT,
    **dict.fromkeys(["origin.chat_id", "origin.thread_id"], (str, int)),
}
# Fields whose value may legitimately stop a job from running without it being unreadable.
STATE = {"enabled", "state", "paused_at", "repeat", "repeat.times", "repeat.completed", "schedule", "schedule.kind",
         "schedule.run_at", "next_run_at", "created_at", "manual_run_at", "quota_hold_until"}


def _misfit(field: str, value: object) -> bool:
    wanted = EXPECTED.get(field)
    if wanted is None or value is None or value is DELETED:
        return False
    if isinstance(value, bool) and bool not in wanted:
        return True
    if isinstance(value, list) and wanted == NAMES:
        return any(not isinstance(v, (str, int)) or isinstance(v, bool) for v in value)
    return not isinstance(value, wanted)


def _check(field: str, value: object) -> None:
    healthy = [_job("aaaaaaaa0001"), _job("aaaaaaaa0002", deliver="origin")]
    victim = _edit(_job("bbbbbbbb0001"), field, value)
    with tempfile.TemporaryDirectory(dir=TMP) as tmp:
        directory = Path(tmp)
        (directory / "cron").mkdir()
        (directory / "cron" / "jobs.json").write_text(json.dumps({"jobs": [healthy[0], victim, healthy[1]]}))
        loaded = decode_all(json.loads((directory / "cron" / "jobs.json").read_text())["jobs"], ZONE)
        CALLED.clear()
        sched, _ = _pass(directory)
        try:
            rows = sched.ledger.history(None, 100)
            for job in healthy:
                mine = [r for r in rows if r.job_id == job["id"]]
                assert [r.status for r in mine] == [Status.COMPLETED], (job["id"], mine)
            unreadable = [u for u in loaded.unreadable if u.index == 1]
            if unreadable:
                assert field == "*" or unreadable[0].field == field.partition(".")[0], (field, unreadable)
                assert not any(r.job_id == "bbbbbbbb0001" for r in rows), "an unreadable job ran"
                return
            victim_id = victim.get("id") if isinstance(victim, dict) else None
            job = loaded.jobs.get(victim_id) if isinstance(victim_id, str) else None
            assert job is not None, f"{field}={value!r}: the edited job vanished without a report"
            ran = any(r.job_id == job.id for r in rows)
            assert ran or not job.runnable or field in STATE or field == "*", f"{field}={value!r}: it did not run"
            if job.no_agent:
                assert job.id not in CALLED, "the model was called for a no_agent job"
            if _misfit(field, value):
                named = {p.field for p in job.problems}
                assert field in named or field.partition(".")[0] in named, (field, value, job.problems)
        finally:
            sched.ledger.close()


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sampled_from([*FIELDS, "*"]).flatmap(
    lambda f: st.tuples(st.just(f), json_values if f == "*" else json_values | st.just(DELETED))))
@example(("repeat", [1, 2]))                       # the kernel lead's first crash: a non-object `repeat`
@example(("origin", "telegram:42"))                # the second: a non-object `origin`
@example(("context_from", 7))                      # the third: a lone number as `context_from`
@example(("repeat.times", math.inf))
@example(("schedule.minutes", 10**30))
@example(("workdir", 5))
@example(("enabled_toolsets", "web"))
@example(("deliver", {"telegram": 1}))
@example(("name", ["a"]))
@example(("timezone", 0))
def test_one_edited_field_never_stops_the_others(edit: tuple[str, object]) -> None:
    _check(*edit)


def test_a_threaded_pass_survives_too() -> None:
    """`serve` runs each claim on its own thread: an exception there would leave the row `running`
    with nobody to finish it. One pass over the kernel lead's three crashes, the way `serve` does it."""
    healthy = _job("aaaaaaaa0001")
    edited = [_edit(_job(f"bbbbbbbb000{i}"), f, v)
              for i, (f, v) in enumerate([("repeat", [1]), ("origin", "x"), ("context_from", 7)])]
    with tempfile.TemporaryDirectory(dir=TMP) as tmp:
        directory = Path(tmp)
        (directory / "cron").mkdir()
        (directory / "cron" / "jobs.json").write_text(json.dumps({"jobs": [healthy, *edited]}))
        home = Home.at(directory)
        sched = Scheduler(jobfile.Store(home, lambda: NOW.at(ZONE)), open_executions(directory),
                          Owner("me", 1, 1), ZONE, Settings(beat_every=3600.0), clock=lambda: NOW)
        work = Work(home, {}, Config(ZONE), Courier(), _turn)
        errors: list[BaseException] = []
        previous = threading.excepthook
        threading.excepthook = lambda args: errors.append(args.exc_value)
        try:
            fires, _ = sched.tick(NOW)
            threads = [threading.Thread(target=sched.execute, args=(f, work.run, work.deliver)) for f in fires]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            assert not errors, errors
            assert not [r for r in sched.ledger.open_rows()], "a run was left open"
        finally:
            threading.excepthook = previous
            sched.ledger.close()
