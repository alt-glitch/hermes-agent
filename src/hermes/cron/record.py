"""A job as the scheduler reads it: one frozen record decoded once from `main`'s stored dict.

`decode` is total: any JSON value gives a `Job` or a `Quarantined` that names what is wrong, so one
malformed record never stops the others (CRON-4). A second record with an id already seen is
quarantined, so a duplicate can never be scheduled twice (CRON-5). The dict as read rides along in
`Job.record`: unknown keys and fields the scheduler does not interpret are written back untouched.

State is one enum derived once from `main`'s three fields (`enabled`, `state`, `paused_at`): a
record with any pause marker is paused, so a half-paused record never fires (CRON-10).
"""
from __future__ import annotations

import enum
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import tzinfo

from hermes.core import clock, ids
from hermes.core.clock import Instant
from hermes.core.ids import JobId
from hermes.core.json import JsonMapping
from hermes.cron.schedule import Every, Once, Schedule, ScheduleError, from_stored


class State(enum.StrEnum):
    SCHEDULED = "scheduled"
    PAUSED = "paused"
    COMPLETED = "completed"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class Job:
    id: JobId
    name: str
    schedule: Schedule
    zone: tzinfo
    state: State
    created_at: Instant | None
    next_run_at: Instant | None
    repeat_times: int | None
    repeat_done: int
    catch_up: bool | None
    grace_minutes: int | None
    record: JsonMapping = field(repr=False, compare=False)
    manual: str | None = None   # `manual_run_at`: a run-now request the scheduler has not taken yet

    @property
    def runnable(self) -> bool:
        return self.state in (State.SCHEDULED, State.ERROR)

    @property
    def prompt(self) -> str:
        return _text(self.record.get("prompt"))

    @property
    def no_agent(self) -> bool:
        return self.record.get("no_agent") is True

    @property
    def script(self) -> str | None:
        return _text(self.record.get("script")).strip() or None

    @property
    def deliver(self) -> str:
        value = self.record.get("deliver")
        if isinstance(value, list):
            value = ",".join(_text(v) for v in value if v)
        return _text(value).strip() or "local"

    @property
    def phase(self) -> Instant | None:
        """Where an interval's lattice sits: the stored next run, else the creation instant."""
        return self.next_run_at or self.created_at


@dataclass(frozen=True, slots=True)
class Quarantined:
    """A stored entry the scheduler will not run, and why (shown by `hermes cron doctor`)."""

    index: int
    id: str | None
    reason: str


def _text(value: object) -> str:
    return "" if value is None else str(value)


def _instant(value: object, zone: tzinfo) -> Instant | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return clock.parse_instant(value, zone)
    except ValueError:
        return None


def _small_int(value: object) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, float) and value.is_integer() and abs(value) < 2**53:
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def state_of(record: JsonMapping) -> State:
    stored = _text(record.get("state")).strip()
    if stored == State.COMPLETED:
        return State.COMPLETED
    paused = stored == State.PAUSED or bool(record.get("paused_at")) or record.get("enabled", True) is False
    if paused:
        return State.PAUSED
    return State.ERROR if stored == State.ERROR else State.SCHEDULED


def job_zone(record: JsonMapping, profile_zone: tzinfo) -> tzinfo:
    """The job's pinned zone, else the profile's; an unknown pin falls back (doctor reports it)."""
    pinned = record.get("timezone")
    if isinstance(pinned, str) and pinned.strip():
        try:
            return clock.named_zone(pinned)
        except clock.UnknownZone:
            return profile_zone
    return profile_zone


def decode(index: int, raw: object, profile_zone: tzinfo) -> Job | Quarantined:
    if not isinstance(raw, dict):
        return Quarantined(index, None, f"entry is a {type(raw).__name__}, not an object")
    stored_id = raw.get("id") or raw.get("job_id")
    if not isinstance(stored_id, str) or not stored_id.strip():
        return Quarantined(index, None, "job has no id")
    try:  # the id names the job's output directory: one that could leave it never runs
        job_id = ids.job_id(stored_id)
    except ids.InvalidId as error:
        return Quarantined(index, stored_id, f"id: {error}")
    zone = job_zone(raw, profile_zone)
    try:
        schedule = from_stored(raw.get("schedule"), zone)
    except ScheduleError as error:
        return Quarantined(index, job_id, f"schedule: {error}")
    stored_repeat = raw.get("repeat")
    repeat: JsonMapping = stored_repeat if isinstance(stored_repeat, dict) else {}
    times = _small_int(repeat.get("times"))
    if times is None and isinstance(schedule, Once):
        times = 1
    grace = _small_int(raw.get("grace_minutes"))
    # `main`'s run-now stamps `next_run_at` with the request and parks the slot it replaced in
    # `manual_run_restore_at`; the schedule is the parked slot, the request an extra fire (CRON-7).
    manual = raw.get("manual_run_at")
    manual = manual if isinstance(manual, str) and manual.strip() else None
    next_run = raw.get("next_run_at")
    if manual is not None and next_run == manual:
        next_run = raw.get("manual_run_restore_at")
    catch_up = raw.get("catch_up")
    return Job(
        id=job_id, name=_text(raw.get("name")).strip() or job_id, schedule=schedule, zone=zone,
        state=state_of(raw), created_at=_instant(raw.get("created_at"), zone),
        next_run_at=_instant(next_run, zone),
        repeat_times=times if times is not None and times > 0 else None,
        repeat_done=max(0, _small_int(repeat.get("completed")) or 0),
        catch_up=catch_up if isinstance(catch_up, bool) else None,
        grace_minutes=grace if grace is not None and 0 <= grace <= 1440 else None, record=raw, manual=manual)


@dataclass(frozen=True, slots=True)
class Loaded:
    jobs: Mapping[JobId, Job]
    quarantined: tuple[Quarantined, ...]


def decode_all(entries: Iterable[object], profile_zone: tzinfo) -> Loaded:
    jobs: dict[JobId, Job] = {}
    bad: list[Quarantined] = []
    for index, raw in enumerate(entries):
        got = decode(index, raw, profile_zone)
        if isinstance(got, Quarantined):
            bad.append(got)
        elif got.id in jobs:
            bad.append(Quarantined(index, got.id, "duplicate id: an earlier record has it and is the one scheduled"))
        else:
            jobs[got.id] = got
    return Loaded(jobs, tuple(bad))


def is_interval(job: Job) -> bool:
    return isinstance(job.schedule, Every)
