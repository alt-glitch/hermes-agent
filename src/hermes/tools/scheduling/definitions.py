"""Merging an authored cron store into a profile's live one (`main`'s `cron/job_definition.py`).

A profile distribution ships `cron/jobs.json`. Its jobs are definitions: the authored fields replace the live
job's, the scheduler's own state (runs, failures, the next slot) stays. A job new to the profile arrives paused
with a reason, so nothing it ships runs before the user has looked at it. A shipped job that cannot be scheduled
(an unknown zone, an unparseable schedule, a one-shot already past for a live job) refuses the whole merge, naming
the job, and nothing is written.
"""

import json
from collections.abc import Mapping
from datetime import datetime, tzinfo
from pathlib import Path

from hermes.core import clock
from hermes.core.json import JsonObject
from hermes.tools.scheduling import jobs as store
from hermes.tools.scheduling.schedule import ScheduleError, to_stored
from hermes.tools.scheduling.tool import arguments
from hermes.tools.scheduling.tool import schedule as timing

# The authored fields (`main`'s JOB_DEFINITION_FIELDS); everything else belongs to the scheduler.
DEFINITION = frozenset({
    "name", "prompt", "skills", "skill", "model", "provider", "base_url", "script", "no_agent", "monitor_script",
    "monitor_url", "context_from", "schedule", "schedule_display", "deliver", "origin", "enabled_toolsets", "workdir",
    "attach_to_session", "reasoning_effort", "failure_deliver", "timezone", "grace_minutes", "catch_up",
    "wrap_response",
})
# Scheduler state a changed schedule invalidates (a slot owed under the old one, a quota hold on it).
_SLOT_STATE = ("pending_slot", "quota_hold", "quota_hold_until", "quota_hold_reason")


def shipped(path: Path) -> dict[str, JsonObject]:
    """The jobs of an authored `jobs.json` by id; `ValueError` for a file that is not a cron store."""
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError) as error:
        raise ValueError(f"cannot read {path.name}: {error}") from None
    entries = data.get("jobs") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise ValueError(f"{path.name} holds no job list")
    return {str(job["id"]): job for job in entries if isinstance(job, dict) and job.get("id")}


def _zone(record: Mapping[str, object], profile_zone: tzinfo) -> tzinfo:
    pinned = record.get("timezone")
    return clock.named_zone(pinned) if isinstance(pinned, str) and pinned else profile_zone


def merge(local: JsonObject, authored: JsonObject, profile_zone: tzinfo, now: datetime) -> JsonObject:
    """*local* with *authored*'s definition and its own scheduler state; `ValueError` when it cannot be scheduled."""
    merged: JsonObject = {key: value for key, value in local.items() if key not in DEFINITION}
    merged.update((key, authored[key]) for key in DEFINITION if key in authored)
    completed = store.repeat(local).get("completed", 0)
    merged["repeat"] = {"completed": completed, "times": store.repeat(authored).get("times")}
    if "timezone" in merged:   # validated before the schedule is read in it (main 21e30a7ea4)
        zone_name = arguments.timezone(merged["timezone"])
        if zone_name is None:
            merged.pop("timezone")
        else:
            merged["timezone"] = zone_name
    if merged.get("grace_minutes", 0) is None:
        merged.pop("grace_minutes")
    zone = _zone(merged, profile_zone)
    text = merged.get("schedule")
    try:
        parsed = timing.parse(text, zone, now) if isinstance(text, str) else timing.from_json(text, zone)
    except ScheduleError as error:
        raise ValueError(str(error)) from None
    if isinstance(text, str) and parsed is not None:
        merged["schedule"] = to_stored(parsed)
    if local.get("schedule") != merged.get("schedule") or local.get("timezone") != merged.get("timezone"):
        for key in _SLOT_STATE:
            merged.pop(key, None)
        if parsed is not None and store.runnable(merged):   # a live job is rescheduled under the new definition
            if "schedule_display" not in authored:
                merged["schedule_display"] = parsed.display
            merged["next_run_at"] = timing.first_run(parsed, zone, now)
        else:
            merged["next_run_at"] = None
    return merged


def import_into(source: Path, home_store: store.Store, reason: str, profile_zone: tzinfo) -> None:
    """Merge the jobs of *source* into *home_store* under its lock: known ids keep their scheduler state, new ones
    arrive paused for *reason*. Nothing is written when a job cannot be merged (`ValueError` naming it)."""
    incoming = shipped(source)
    now = home_store.now()
    stamp = now.isoformat()
    seed: JsonObject = {"enabled": False, "state": "paused", "paused_at": stamp, "paused_reason": reason,
                        "created_at": stamp, "next_run_at": None}
    with home_store.editing() as jobs:
        merged: list[JsonObject] = []
        for local in jobs.records():
            authored = incoming.pop(str(local.get("id")), None)
            merged.append(local if authored is None else _named(local, authored, profile_zone, now))
        merged += [_named({"id": job_id, **seed}, authored, profile_zone, now) for job_id, authored in incoming.items()]
        jobs.entries = list(merged)
        jobs.changed = True


def _named(local: JsonObject, authored: JsonObject, profile_zone: tzinfo, now: datetime) -> JsonObject:
    try:
        return merge(local, authored, profile_zone, now)
    except ValueError as error:
        raise ValueError(f"cron job {authored.get('name') or local.get('id')!r}: {error}") from None
