"""The mobile connector's follow-up reply for a phone that answers late or never (main's device/continuation.py),
with the SDK's stand-in host and the connector's real device store on a clock the test moves.

What main's fix history guards: a reply noted for a pending request is handed to the scheduler once its request
expires, by a timer at the deadline (plus a backoff), for a phone that never answers; the job is named
`hermes-mobile-device-access-<request id>`, runs once in a minute, delivers by push with only the device tools and
asks the agent to answer the person's original request; a reply is scheduled once, also when a previous attempt
created the job and stopped before marking it (the name is looked up first); a refused schedule is retried by the
next attempt; closing the activation stops its timers.
"""

import importlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from hermes_plugin import PluginError, testing

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "hermes-mobile-app-connector"
LOADED = testing.load(PLUGIN)
bridge: Any = importlib.import_module(f"{LOADED.package}.bridge")
continuation: Any = importlib.import_module(f"{LOADED.package}.continuation")
TOKEN = "t" * 40


class Held:
    """A timer the test fires by hand."""

    def __init__(self, delay: float, action: Callable[[], None]) -> None:
        self.delay, self.action, self.started, self.cancelled = delay, action, False, False

    def start(self) -> None:
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def world(tmp_path: Path) -> tuple[Any, Any, Clock, list[Held], str]:
    clock, timers = Clock(), []
    plugin = testing.FakePlugin(id="hermes-mobile-app-connector", root=PLUGIN, data_dir=tmp_path / "data",
                                home=tmp_path)
    store = bridge.Store(tmp_path / "bridge.db", clock=clock)
    store.register("phone-1", "Ada's phone", ["location.read"], TOKEN, {"calendar_ids": [], "health_metrics": []},
                   [])
    request = store.request("location.current", {}, device="phone-1")
    store.defer_reply(request["id"], "Where am I?", str(tmp_path))

    def timer(delay: float, action: Callable[[], None]) -> Held:
        timers.append(Held(delay, action))
        return timers[-1]

    followups = continuation.Followups(plugin, timer=timer)
    return plugin, (followups, store), clock, timers, request["id"]


def test_a_phone_that_never_answers_gets_the_reply_scheduled_at_the_deadline(world) -> None:
    plugin, (followups, store), clock, timers, request_id = world
    followups.at_deadline(store, request_id)
    assert [(t.delay, t.started) for t in timers] == [(300 + 1, True)]  # the 5-minute deadline, then 1 s
    followups.reconcile(store)
    assert plugin.cron.jobs == {}  # not ready before the deadline
    clock.now += 301
    timers[0].action()
    [job] = plugin.cron.jobs.values()
    assert job.name == f"hermes-mobile-device-access-{request_id}"
    assert (job.schedule, job.repeat, job.deliver, job.toolsets) == ("in 1m", 1, "push", ("mobile_device",))
    assert f"request_id=\"{request_id}\"" in job.prompt and job.prompt.endswith('Original request: "Where am I?"')
    assert len(timers) == 1  # scheduled: nothing left to wait for
    followups.reconcile(store)
    assert len(plugin.cron.jobs) == 1


def test_a_job_created_before_a_crash_is_not_created_again(world) -> None:
    plugin, (followups, store), clock, _timers, request_id = world
    clock.now += 301
    before = plugin.cron.ensure(f"hermes-mobile-device-access-{request_id}", prompt="p", schedule="in 1m")
    followups.reconcile(store)
    assert list(plugin.cron.jobs) == [before]
    assert store.reply_due(request_id) is None  # marked with that job


def test_a_refused_schedule_is_tried_again_and_closing_stops_the_timers(world) -> None:
    plugin, (followups, store), clock, timers, request_id = world
    name = f"hermes-mobile-device-access-{request_id}"
    plugin.cron.jobs.update({"a": testing.FakeJob(name), "b": testing.FakeJob(name)})  # ambiguous: refused
    clock.now += 301
    followups.at_deadline(store, request_id)
    timers[0].action()
    assert len(plugin.cron.jobs) == 2 and store.reply_due(request_id) is not None
    assert [t.delay for t in timers] == [1, 2]  # backing off
    with pytest.raises(PluginError):
        plugin.cron.ensure(name, prompt="p", schedule="in 1m")
    followups.close()
    assert timers[1].cancelled
    followups.at_deadline(store, request_id)
    assert len(timers) == 3 and not timers[2].started
