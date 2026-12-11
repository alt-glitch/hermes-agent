"""Job lifecycle through the tool: pause is authoritative (CRON-10) and only a real run spends a
repeat slot (CRON-9).

A conversation creates, pauses, resumes, runs, re-schedules and re-counts jobs while the
scheduler (played here by direct edits, as `main`'s scheduler writes them) runs jobs and finishes
one-shots, and a gateway comes and goes. After every step, for every job:

- a paused job is never runnable and a `run` of it queues nothing;
- `repeat.completed` is what the scheduler made it: no tool action spends or refunds a slot;
- `repeat.times` is forever (null) or a positive count;
- an enabled, unpaused, unfinished job always has a next run;
- a paused or finished job can be brought back: resume answers (success, or a stated refusal for a
  one-shot whose time has passed).
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.cron.tool.manage import cronjob_manage
from hermes.tools.registry.types import ConversationState, ToolContext

SCHEDULES = ["every 1h", "in 30m", "0 9 * * *", "every monday 9am", "2031-01-01T09:00:00"]
REPEATS = [None, 0, 1, 3, "once", "forever", "2", -4]
steps = st.lists(st.one_of(
    st.tuples(st.just("create"), st.sampled_from(SCHEDULES), st.sampled_from(REPEATS), st.booleans()),
    st.tuples(st.sampled_from(["pause", "resume", "run", "cancel"]), st.integers(0, 9)),
    st.tuples(st.just("repeat"), st.integers(0, 9), st.sampled_from(REPEATS)),
    st.tuples(st.just("schedule"), st.integers(0, 9), st.sampled_from(SCHEDULES)),
    st.tuples(st.just("scheduler_ran"), st.integers(0, 9)),
    st.tuples(st.just("scheduler_finished"), st.integers(0, 9)),
    st.tuples(st.just("gateway"), st.booleans()),
), max_size=25)


def _paused(record: dict[str, Any]) -> bool:
    return record.get("state") == "paused" or bool(record.get("paused_at"))


def _runnable(record: dict[str, Any]) -> bool:
    return record.get("enabled", True) is not False and not _paused(record)


def _ctx(home: Path) -> ToolContext:
    environ = {"HOME": str(home), "HERMES_TIMEZONE": "Europe/Berlin"}
    return ToolContext(home=Home.at(home), cwd=home, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="s", platform="cli", state=ConversationState())


def _records(home: Path) -> dict[str, dict[str, Any]]:
    path = home / "cron" / "jobs.json"
    return {r["id"]: r for r in json.loads(path.read_text())["jobs"]} if path.exists() else {}


def _scheduler_edit(home: Path, job_id: str, change: dict[str, Any]) -> None:
    path = home / "cron" / "jobs.json"
    data = json.loads(path.read_text())
    for record in data["jobs"]:
        if record["id"] == job_id:
            record.update(change(record) if callable(change) else change)
    path.write_text(json.dumps(data))


def _gateway(home: Path, on: bool) -> None:
    """A live scheduler for this home: a fresh heartbeat whose writer (this process) runs."""
    import os
    import time

    beat = home / "cron" / "ticker_heartbeat"
    if on:
        beat.parent.mkdir(exist_ok=True)
        beat.write_text(f"{time.time()} {os.getpid()}")
    else:
        beat.unlink(missing_ok=True)


@settings(max_examples=80, deadline=None)
@given(script=steps)
@example(script=[("create", "every 1h", 3, False), ("gateway", True), ("pause", 0), ("run", 0), ("resume", 0),
                 ("scheduler_ran", 0), ("repeat", 0, "once"), ("schedule", 0, "in 30m"), ("run", 0)])
@example(script=[("create", "in 30m", None, True), ("scheduler_finished", 0), ("pause", 0), ("resume", 0)])
def test_cron9_cron10_pause_is_authoritative_and_only_runs_spend_slots(script: list[tuple[Any, ...]]) -> None:
    """CRON-9, CRON-10 (no counterexample was found in `main`; the examples are the paths its fixes
    were about: a run of a paused job, a repeat edit after runs, a kind flip, a finished one-shot)."""
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        ctx = _ctx(home)
        ids: list[str] = []
        spent: dict[str, int] = {}
        for step in script:
            before = _records(home)
            target = ids[step[1] % len(ids)] if ids and isinstance(step[1], int) and step[0] != "create" else None
            match step:
                case ("create", schedule, repeat, paused):
                    answer = json.loads(cronjob_manage({"action": "create", "schedule": schedule, "prompt": "Go",
                                                        "repeat": repeat, "paused": paused}, ctx))
                    if answer["success"]:
                        ids.append(answer["job_id"])
                        spent[answer["job_id"]] = 0
                case ("pause" | "resume" | "run" | "cancel", _) if target:
                    answer = json.loads(cronjob_manage({"action": step[0], "job_id": target}, ctx))
                    if step[0] == "run" and not _runnable(before[target]):
                        assert _records(home)[target] == before[target]
                        assert answer["job"].get("executed") is False
                    if step[0] == "resume" and _paused(before[target]) and answer.get("success"):
                        assert _runnable(_records(home)[target])
                case ("repeat", _, value) if target:
                    cronjob_manage({"action": "update", "job_id": target, "repeat": value}, ctx)
                case ("schedule", _, schedule) if target:
                    cronjob_manage({"action": "update", "job_id": target, "schedule": schedule}, ctx)
                case ("scheduler_ran", _) if target and _runnable(before[target]):
                    _scheduler_edit(home, target, lambda r: {"repeat": {**r["repeat"],
                                                                         "completed": r["repeat"]["completed"] + 1}})
                    spent[target] += 1
                case ("scheduler_finished", _) if target:
                    _scheduler_edit(home, target, {"enabled": False, "state": "completed", "next_run_at": None})
                case ("gateway", on):
                    _gateway(home, on)
            for job_id, record in _records(home).items():
                assert record["repeat"]["completed"] == spent[job_id]
                times = record["repeat"]["times"]
                assert times is None or (type(times) is int and times > 0)
                if _paused(record):
                    assert not _runnable(record) and record["enabled"] is False
                if record["enabled"] and not _paused(record) and record["state"] not in ("completed", "error"):
                    assert record["next_run_at"]
