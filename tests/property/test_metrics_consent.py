"""Shared metrics: properties mined from `main`'s fix history, against the real store, the real sender and
a local stand-in for the ingest service (`tests/e2e/metrics_capture.py`; no real network).

- Nothing is sent without consent (`main` 5e380d95ba, 613849c190, 67d152bc7e): whatever the order of
  answers, days and counted rows, every package that reaches the service covers one whole UTC day inside
  a stretch of time the profile was observed consenting, from before that day began to after it ended.
- Turning `send` off stops sending at once (`main` d0a7144ba1, 8ddff33e4c "consent-revocation leak"): a
  pass that has sent one package sends no other once config.yaml says no, and the window closes.
- Turning collection off stops counting at once, and a "No" leaves no store behind.
- Nothing but closed sets, buckets and public names leaves (`main`'s contract; 0438ca2da5, a1d8264f09):
  hostile text in a reply, a tool's name, arguments and output, a custom endpoint's model and URL, and an
  error never appears in a package, and every package validates against `main`'s v4 schema.
"""

import json
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jsonschema
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from tests.e2e import metrics_capture

from hermes.agent.events import EndReason, Replied, ToolFinished, ToolStarted, TurnEnded, TurnResult
from hermes.agent.metering import Attribution, Meter
from hermes.core import metrics as m
from hermes.core.owner import Background
from hermes.core.units import Seconds
from hermes.model import AssistantTurn, Finish, RouteRequest, Usage, resolve
from hermes.model.types import ToolCall
from hermes.store.metrics import Metrics, MetricsStore, Sender, store_path
from hermes.tools import Status, ToolSurface

# main's schema (hermes_cli/observability/schemas/ at 770108ef16), committed byte for byte with the contracts.
SCHEMA = Path(__file__).resolve().parents[2] / "contracts/telemetry/hermes.shared_metrics.v4.schema.json"
RESOURCE = m.resource("1.0.0", "linux", "x86_64", "git")
START = datetime(2026, 3, 1, 9, tzinfo=UTC)


def _consent(home: Path, endpoint: str, *, enabled: bool, send: bool) -> None:
    (home / "config.yaml").write_text(
        f"telemetry:\n  shared_metrics:\n    enabled: {str(enabled).lower()}\n    send: {str(send).lower()}\n"
        f"    offer_version: 2\n    endpoint: {endpoint}\n")


@dataclass(frozen=True)
class Step:
    hours: int        # how far the clock moved since the last step
    on: bool          # the profile's answer during this step (collection and sending together)
    rows: int         # tasks counted during it


steps = st.lists(st.builds(Step, st.integers(1, 60), st.booleans(), st.integers(0, 3)), min_size=1, max_size=8)


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(script=steps)
def test_no_package_leaves_without_consent_around_its_whole_day(tmp_path_factory: pytest.TempPathFactory,
                                                                script: list[Step]) -> None:
    home = tmp_path_factory.mktemp("home")
    capture = metrics_capture.serve()
    observed: list[tuple[datetime, bool]] = []
    now = START
    try:
        for step in script:
            now += timedelta(hours=step.hours)
            _consent(home, capture.url, enabled=step.on, send=step.on)
            moment = now
            recorder = Metrics(home, RESOURCE, now=lambda moment=moment: moment)
            for _ in range(step.rows):
                recorder.record(m.TaskStarted("one_shot", "cli"))
            recorder.close()   # a process ends: the exit flush packages, reconciles and sends
            observed.append((now, step.on))
    finally:
        capture.close()
    if not any(on for _, on in observed):
        assert capture.packages == []
        assert not store_path(home).exists() or not MetricsStore(home).counters()
    for package in capture.packages:
        start = datetime.fromisoformat(package["period_start"])
        end = datetime.fromisoformat(package["period_end"])
        assert end - start == timedelta(days=1)
        before = [i for i, (t, on) in enumerate(observed) if on and t <= start]
        after = [j for j, (t, on) in enumerate(observed) if on and t >= end]
        assert before and after, (package["period_start"], observed)
        first, last = max(before), min(after)
        assert all(on for _, on in observed[first:last + 1]), (package["period_start"], observed)


def test_turning_send_off_mid_pass_stops_the_next_package_and_closes_the_window(tmp_path: Path) -> None:
    capture = metrics_capture.serve()
    capture.hold = threading.Event()
    _consent(tmp_path, capture.url, enabled=True, send=True)
    store = MetricsStore(tmp_path)
    store.reconcile(True, START)                                   # opted in
    for day in (1, 2, 3):                                          # three counted days
        store.record(m.TaskStarted("one_shot", "cli"), RESOURCE, START + timedelta(days=day))
    later = START + timedelta(days=6)
    store.package_due(later)
    store.reconcile(True, later)
    consent = Metrics(tmp_path, RESOURCE).consent
    owner = Background("test-sender")
    try:
        job = owner.thread("pass", lambda _stop: Sender(store, capture.url, lambda: consent().send,
                                                        now=lambda: later).run())
        assert capture.wait_for(1)                                 # the first package is mid-POST
        _consent(tmp_path, capture.url, enabled=True, send=False)  # the user says stop
        capture.hold.set()
        job.wait(Seconds(15))
    finally:
        capture.hold.set()
        owner.close()
        capture.close()
    assert len(capture.packages) == 1
    states = [state for _id, state, _attempts in store.sends()]
    assert states.count("sent") == 1 and len(states) == 3
    with store._read() as db:
        assert [row[0] is not None for row in db.execute("SELECT closed_at FROM send_consent_windows")] == [True]


def test_turning_collection_off_drops_rows_at_once(tmp_path: Path) -> None:
    _consent(tmp_path, "https://telemetry.invalid/v1/telemetry", enabled=True, send=False)
    recorder = Metrics(tmp_path, RESOURCE)
    recorder.record(m.TaskStarted("interactive", "cli"))
    _consent(tmp_path, "https://telemetry.invalid/v1/telemetry", enabled=False, send=False)
    recorder.record(m.TaskStarted("interactive", "cli"))
    recorder.record(m.SlashCommand("help", "cli"))
    recorder.close()
    assert [(name, value) for _d, name, _dims, value, _p in MetricsStore(tmp_path).counters()] == [
        ("hermes.install.milestone", 1), ("hermes.task_run.started", 1)]   # the first task, and its milestone


def test_a_profile_that_never_said_yes_gets_no_store(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("model: {provider: openrouter}\n")
    recorder = Metrics(tmp_path, RESOURCE)
    recorder.activate()
    recorder.record(m.TaskStarted("interactive", "cli"))
    recorder.close()
    assert not (tmp_path / "telemetry").exists()


marker = st.text("abcdefghijklmnopqrstuvwxyz0123456789", min_size=6, max_size=12).map(lambda s: f"zq{s}")


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(secret=marker, tool=marker, model=marker, words=st.text(min_size=1, max_size=40))
def test_hostile_text_never_reaches_a_package(tmp_path_factory: pytest.TempPathFactory, secret: str, tool: str,
                                              model: str, words: str) -> None:
    home = tmp_path_factory.mktemp("home")
    _consent(home, "https://telemetry.invalid/v1/telemetry", enabled=True, send=False)
    recorder = Metrics(home, RESOURCE, now=lambda: START)
    route = resolve(RouteRequest(provider="custom", model=model, base_url=f"https://{secret}.example/v1/{secret}",
                                 api_key=f"sk-{secret}"), {})
    meter = Meter(recorder, Attribution.of("cli"), lambda: ToolSurface(()), lambda: route, lambda: 128_000)
    sink = meter.turn(lambda _event: None)
    call = ToolCall(f"call_{secret}", tool, json.dumps({"path": f"/home/{secret}/notes", "q": words}))
    reply = AssistantTurn(f"{words} {secret}", (call,), Finish.TOOL_CALLS, Usage(1200, 30, 1230), reasoning=secret,
                          reported_model=model)
    sink(Replied(reply, route))
    sink(ToolStarted(call))
    sink(ToolFinished(call, Status.ERROR, f"Traceback: {secret} {words}", 40, False))
    sink(TurnEnded(TurnResult(EndReason.ANSWER, text=f"{secret} {words}", error=f"boom {secret}",
                              exit_reason=secret)))
    meter.end()
    recorder.close()
    [package] = [json.loads(p.read_text()) for p in (store_path(home).parent / "outbox").glob("*.json")]
    jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text())).validate(package)
    text = json.dumps(package)
    for hostile in (secret, tool, model):
        assert hostile not in text
