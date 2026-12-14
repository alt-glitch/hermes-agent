"""The `cronjob_manage` tool: create, list, update, pause, resume, remove, run and cancel cron jobs.

Every action reads and writes `<home>/cron/jobs.json` the way `main` does, so `main`'s scheduler and
`hermes cron` read what this writes. Answers are `main`'s, key for key: a success body is indented
JSON, a refusal the one-line error envelope.

This build has no scheduler of its own. `run` therefore hands the job to the scheduler serving
this home (the gateway's ticker) by stamping it due now, which is how `main` queues a run for a
gateway; with no scheduler running it says so instead of running the job in the turn.
"""

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from hermes.core import ids
from hermes.core.json import JsonMapping, JsonObject
from hermes.core.profiles import ownership
from hermes.tools.registry.dispatch import tool_error
from hermes.tools.registry.types import ToolContext
from hermes.tools.scheduling import jobs as _store
from hermes.tools.scheduling import removal
from hermes.tools.scheduling.jobs import AmbiguousReference, StoreError
from hermes.tools.scheduling.schedule import kind, to_stored
from hermes.tools.scheduling.tool import arguments, executions, scan, summary
from hermes.tools.scheduling.tool import changes as _update_mod
from hermes.tools.scheduling.tool import schedule as _schedule
from hermes.tools.scheduling.tool.context import Call

NOT_RUNNABLE = "Job is paused/disabled; resume it before running."
_CLAIM_TTL_SECONDS = 300
_SKIP_MISSED, _RESUMED_AT, _RESTORE = "skip_missed_on_resume", "skip_missed_resumed_at", "manual_run_restore_at"
QUEUED_NOTE = ("The job was queued for the running scheduler's next tick (within a minute); it runs in its own "
               "fresh session and its outcome is recorded on the job (cronjob(action='list')). Do not wait or "
               "poll — just continue.")
NO_SCHEDULER = ("This job cannot run now: no scheduler is running for this profile, and jobs run only in the "
                "gateway's scheduler. Start the gateway (hermes gateway install / hermes gateway start) — its "
                "ticker runs the job on schedule, and a run requested then starts within a minute.")


def _dumps(payload: Mapping[str, object]) -> str:
    return json.dumps(payload, indent=2)


def _refuse(message: str) -> str:
    return tool_error(message, success=False)


@dataclass(frozen=True, slots=True)
class ModelEdit:
    """The editor's change to a job's model: pin a (provider, model), reset to the profile default, or neither.
    Asking for both is refused when the edit is applied."""
    pin: tuple[str, str] | None = None
    reset: bool = False

    def apply(self, record: JsonObject) -> None:
        if self.pin is not None:
            provider, model = (part.strip() for part in self.pin)
            if self.reset or not provider or not model:
                raise ValueError("Select both a provider and model or use the profile default.")
            record.update(provider=provider, model=model, base_url=None)
        elif self.reset:
            record.update(provider=None, model=None, base_url=None)


@dataclass(frozen=True, slots=True)
class OperatorOptions:
    """Explicit editor changes. A model calling the tool cannot supply a model or endpoint."""
    model: ModelEdit = ModelEdit()
    catch_up: Literal["default", "run", "skip"] | None = None
    suggestion: str = ""
    enabled: bool | None = None
    resume: bool = False
    origin: JsonObject | None = None   # where a created job came from when no chat made it (`main`'s API server)

    def apply(self, record: JsonObject) -> None:
        self.model.apply(record)
        if self.origin is not None:
            record["origin"] = self.origin
        if self.catch_up is not None:
            record["catch_up"] = {"default": None, "run": True, "skip": False}[self.catch_up]


def cronjob_manage(args: JsonMapping, ctx: ToolContext, *, editor: OperatorOptions | None = None,
                   expected: str | None = None) -> str:
    call = Call.of(args, ctx, expected=expected, resume_on_run=editor is not None and editor.resume)
    action = str(args.get("action") or "")
    verb = action.strip().lower()
    try:
        if verb == "create":
            return _create(call, editor)
        if verb == "list":
            return _list(call)
        job_id = call.a["job_id"]
        if not job_id:
            return _refuse(f"job_id is required for action '{verb}'")
        try:
            jobs = call.store.read()
            # A reviewed RPC snapshot always names an exact ID. It must never fall back to a job by name.
            record = jobs.find(job_id, expected=expected) if expected is not None else jobs.resolve(str(job_id))
        except AmbiguousReference as error:
            return _dumps({"success": False, "error": str(error), "matches": [
                {"id": m["id"], "name": m.get("name"), "schedule": m.get("schedule_display"),
                 "next_run_at": m.get("next_run_at")} for m in error.matches]})
        if record is None:
            return _dumps({"success": False, "error": f"Job with ID or name '{job_id}' not found. Use "
                           "cronjob(action='list') to inspect jobs."})
        if verb == "update":
            return _update(call, _store.view(record), editor)
        handler = _ACTIONS.get(verb)
        if handler is None:
            return _refuse(f"Unknown cron action '{action}'")
        return handler(call, _store.view(record))
    except (ValueError, StoreError, OSError) as error:
        return _refuse(str(error))


# --- create ------------------------------------------------------------------------------------


def _create_refusal(c: Call, deliver: str | None, failure: str | None, skills: list[str]) -> str | None:
    a = c.a
    if not a["schedule"]:
        return "schedule is required for create"
    if a["no_agent"] and not a["script"]:
        return ("create with no_agent=True requires a script — the script is the job. In no_agent mode the LLM is "
                "skipped entirely: prompt and skills are ignored, non-empty stdout is delivered verbatim, empty "
                "stdout sends nothing (watchdog pattern), and a non-zero exit or timeout sends an error alert.")
    if not a["no_agent"] and not a["prompt"] and not skills:
        return "create requires either prompt or at least one skill"
    return ((scan.scan_prompt(str(a["prompt"])) if a["prompt"] else None)
            or (arguments.script_path(str(a["script"]), c.ctx.home) if a["script"] else None)
            or (arguments.script_path(str(a["monitor_script"]), c.ctx.home) if a["monitor_script"] else None)
            or arguments.bot_chat(deliver, c.ctx.home) or arguments.bot_chat(failure, c.ctx.home)
            or arguments.inbox_for_script(bool(a["no_agent"]), deliver, failure)
            or (c.missing_ref(a["context_from"]) if a["context_from"] else None))


def _create(c: Call, editor: OperatorOptions | None) -> str:
    a, environ = c.a, c.ctx.environ
    deliver, failure = arguments.deliver_param(a["deliver"]), arguments.deliver_param(a["failure_deliver"])
    skills = _store.skills(a["skill"], a["skills"])
    if refusal := _create_refusal(c, deliver, failure, skills):
        return _refuse(refusal)
    record = _new_record(c, deliver, failure, skills)
    if editor is not None:
        editor.apply(record)
    with c.store.editing() as jobs:
        if editor and editor.suggestion:
            # A crash after jobs.json was committed but before suggestions.json
            # was updated must not create another job when the user retries.
            previous = next((r for r in jobs.records() if r.get("suggestion_id") == editor.suggestion), None)
            if previous is not None:
                return _dumps({"success": True, "job_id": previous["id"], "name": previous.get("name"),
                               "schedule": previous.get("schedule_display"), "deliver": previous.get("deliver")})
            record["suggestion_id"] = editor.suggestion
        jobs.add(record)
    message = " ".join(filter(None, (
        f"Cron job '{record['name']}' created.",
        "Created PAUSED — resume to schedule, or explicitly run now." if not record["enabled"] else None,
        summary.local_notice(record, deliver, environ))))
    result = {"success": True, "job_id": record["id"], "name": record["name"], "skill": record["skill"],
              "skills": record["skills"], "schedule": record["schedule_display"], "repeat": summary.repeat_text(record),
              "deliver": record["deliver"], "next_run_at": record["next_run_at"], "job": summary.summary(record),
              "message": message, **summary.liveness(c.ctx.home)}
    if notes := summary.guidance(record, deliver):
        result["guidance"] = notes
    return _dumps(result)


def _new_record(c: Call, deliver: str | None, failure: str | None, skills: list[str]) -> JsonObject:
    a, paused = c.a, c.a["paused"]
    if not isinstance(paused, bool):
        raise ValueError("paused must be a boolean.")
    if a["paused_reason"] is not None and not isinstance(a["paused_reason"], str):
        raise ValueError("paused_reason must be a string.")
    if a["paused_reason"] is not None and not paused:
        raise ValueError("paused_reason requires paused=True.")
    zone_name = arguments.timezone(a["timezone"])
    now = c.now()
    schedule = _schedule.parse(str(a["schedule"]), c.job_zone(zone_name), now)
    times = arguments.repeat_times(a["repeat"])
    once = isinstance(schedule, _schedule.Once)
    times = 1 if once and times is None else times
    first = schedule.run_at if isinstance(schedule, _schedule.Once) else None
    origin = summary.origin(c.ctx.environ, c.ctx.async_delivery, first, now)
    deliver, origin = c.chat_delivery(c.session_deliver(deliver), origin)
    script = arguments.optional_text(a["script"])
    knobs: JsonObject = {"enabled_toolsets": arguments.toolsets(a["enabled_toolsets"]),
             "workdir": arguments.workdir(arguments.optional_text(a["workdir"]), c.ctx.environ),
             "grace_minutes": arguments.grace_minutes(a["grace_minutes"]),
             "catch_up": arguments.tristate(a["catch_up"], "catch_up", "use the default"),
             "wrap_response": arguments.tristate(c.wrap_response(), "wrap_response", "inherit cron.wrap_response")}
    monitor_script = arguments.optional_text(a["monitor_script"])
    monitor_url = arguments.optional_text(a["monitor_url"])
    arguments.mode(monitor_script, monitor_url, bool(a["no_agent"]), script)
    arguments.schedule_knobs(kind(schedule), zone_name, knobs["grace_minutes"])
    prompt = _store.text(a["prompt"]).strip()
    if not prompt and not script and not skills:
        raise ValueError(_update_mod.EMPTY_PAYLOAD)
    if scan.lifecycle_command(prompt, c.ctx.home.path / "scripts" / script if script else None):
        raise ValueError(scan.LIFECYCLE_REFUSAL)
    label = prompt or (skills[0] if skills else None) or (script if a["no_agent"] else None) or "cron job"
    provider, model = c.main_pin() if a["pinned"] else (None, None)
    next_run = _schedule.first_run(schedule, c.job_zone(zone_name), now)
    stamp = c.now().isoformat()
    refs = a["context_from"]
    if a["continuity"] is not None:
        refs = arguments.continuity(refs, bool(a["continuity"]))
    refs = [refs] if isinstance(refs, str) else refs
    record: JsonObject = {
        "id": uuid.uuid4().hex[:12], "name": a["name"] or label[:50].strip(), "prompt": prompt, "skills": [*skills],
        "skill": skills[0] if skills else None, "model": model, "provider": provider, "base_url": None,
        "script": script, "no_agent": bool(a["no_agent"]), "monitor_script": monitor_script,
        "monitor_url": monitor_url, "monitor_state": None,
        "context_from": ([*arguments.str_list(refs)] or None) if isinstance(refs, list) else None,
        "schedule": to_stored(schedule), "schedule_display": schedule.display,
        "repeat": {"times": times, "completed": 0}, "enabled": not paused,
        "state": "paused" if paused else "scheduled", "paused_at": stamp if paused else None,
        "paused_reason": ((a["paused_reason"] or "").strip() or "Created paused; awaiting operator approval.")
        if paused else None,
        "created_at": stamp, "next_run_at": None if paused else next_run, "last_run_at": None, "last_status": None,
        "last_error": None, "last_delivery_error": None, "last_delivery_unverified": None, "last_failure": None,
        "failure_streak": 0, "deliver": deliver or ("origin" if origin else "local"),
        "origin": origin, "enabled_toolsets": knobs["enabled_toolsets"], "workdir": knobs["workdir"],
    }
    optional = {"attach_to_session": a["attach_to_session"] if isinstance(a["attach_to_session"], bool) else None,
                "failure_deliver": arguments.optional_text(c.session_deliver(failure)),
                "timezone": zone_name, "grace_minutes": knobs["grace_minutes"], "catch_up": knobs["catch_up"],
                "wrap_response": knobs["wrap_response"]}
    record.update({k: v for k, v in optional.items() if v is not None})
    return record


# --- list, remove, pause, resume, run, cancel ---------------------------------------------------


def _list(c: Call) -> str:
    records = c.store.read().records()
    if not c.a["include_disabled"]:
        records = [r for r in records if r.get("enabled", True)]
    jobs = [summary.summary(_store.view(r)) for r in records]
    result: JsonObject = {"success": True, "count": len(jobs), "jobs": [*jobs]}
    if jobs:
        result.update(summary.liveness(c.ctx.home, plural=True))
    return _dumps(result)


def _remove(c: Call, job: JsonObject) -> str:
    job_id = ids.job_id(job["id"])
    if any(sep in job_id for sep in "/\\") or job_id in (".", ".."):
        raise ValueError(f"Invalid cron job id for output path: {job_id!r}")

    def cleanup() -> None:
        if (live := executions.live_execution(c.store.cron_dir, job_id)) is not None:
            executions.request_cancel(c.store.cron_dir, live, "job removed while running")
        removal.cleanup(c.store, job_id)

    with c.store.editing() as jobs:
        if jobs.find(job_id, expected=c.expected) is None:
            return _refuse(f"Failed to remove job '{job_id}'")
        jobs.drop(job_id)
        jobs.after_write.append(cleanup)
    return _dumps({"success": True, "message": f"Cron job '{job['name']}' removed.",
                   "removed_job": {"id": job_id, "name": job["name"], "schedule": job.get("schedule_display")}})


def _pause_updates(c: Call, job: JsonObject) -> JsonObject:
    if _store.terminal(job) and not _store.recoverable_error(job):
        raise ValueError(f"Cannot pause '{job.get('name', job['id'])}': it has finished and has no scheduled runs "
                         "left.")
    return {"enabled": False, "state": "paused", "paused_at": c.now().isoformat(), "paused_reason": c.a["reason"]}


def _resume_updates(c: Call, job: JsonObject) -> JsonObject:
    zone = c.job_zone(job.get("timezone"))
    schedule = _schedule.from_json(job.get("schedule"), zone)
    now, skip_missed = c.now(), bool(job.get(_SKIP_MISSED))
    stored = _schedule.instant(job.get("next_run_at"), zone)
    recurring = schedule is not None and not isinstance(schedule, _schedule.Once)
    if recurring and not skip_missed and stored is not None and stored <= now:
        nxt = job["next_run_at"]  # a slot missed while paused stays due; the scheduler's catch-up rule decides
    else:
        nxt = _schedule.next_run(schedule, zone, now) if schedule else None
    due = _schedule.instant(nxt, zone)
    if isinstance(schedule, _schedule.Once) and (nxt is None or (skip_missed and due and due <= now)):
        raise ValueError(f"Cannot resume: one-shot time {schedule.run_at} is in the past (grace window: "
                         f"{0 if skip_missed else _schedule.ONESHOT_GRACE_SECONDS}s) and will never fire.")
    updates: JsonObject = {"enabled": True, "state": "scheduled", "paused_at": None, "paused_reason": None,
                           "next_run_at": nxt}
    if skip_missed:
        updates |= {_SKIP_MISSED: None, _RESUMED_AT: now.isoformat()}
    return updates


def _pause(c: Call, job: JsonObject) -> str:
    updated = c.change(ids.job_id(job["id"]), _pause_updates(c, job))
    return _dumps({"success": True, "job": summary.summary(updated)})


def _resume(c: Call, job: JsonObject) -> str:
    updated = c.change(ids.job_id(job["id"]), _resume_updates(c, job))
    return _dumps({"success": True, "job": summary.summary(updated)})


def _claim_live(job: JsonObject, c: Call) -> bool:
    claim = job.get("fire_claim")
    at = _schedule.instant(claim.get("at"), c.zone) if isinstance(claim, dict) else None
    return at is not None and 0 <= (c.now() - at).total_seconds() < _CLAIM_TTL_SECONDS


def _run(c: Call, displayed: JsonObject) -> str:
    """Queue one run in the same locked edit that approves the paused job, if requested.
    Only the operator may opt in to resume. A tool argument cannot grant that permission."""
    if marker := ownership.marker(c.store.home):
        return _refuse(marker.message())
    extra = c.a["prompt"] or None
    if extra and (blocked := scan.scan_prompt(str(extra))):
        return _refuse(blocked)
    key = ids.job_id(displayed["id"])
    with c.store.editing() as jobs:
        job = jobs.find(key, expected=c.expected)
        if job is None:
            raise ValueError(f"Job '{key}' not found.")
        paused = not _store.runnable(job)
        if (paused and not c.resume_on_run) or (_store.terminal(job) and not _store.recoverable_error(job)):
            skipped = NOT_RUNNABLE
        elif _claim_live(job, c) or executions.live_execution(c.store.cron_dir, key):
            skipped = "Job is already being fired by the scheduler; not run again."
        else:
            skipped = None
        if skipped:
            shown = {**summary.summary(_store.view(job)), "executed": False, "execution_success": False,
                     "execution_skipped": skipped}
            return _dumps({"success": True, "job": shown})
        if not summary.scheduler_alive(c.ctx.home):
            return _dumps({"success": False, "error": NO_SCHEDULER})

        now = c.now()
        queued = job.get("manual_run_at") is not None and job["manual_run_at"] == job.get("next_run_at")
        restore = job.get(_RESTORE, job.get("next_run_at")) if queued else job.get("next_run_at")
        if paused:
            # A manual fire keeps the next future occurrence. Never replay missed slots
            # alongside it or leave a job created paused without its first scheduled run.
            zone = c.job_zone(job.get("timezone"))
            due = _schedule.instant(restore, zone)
            if due is None or due <= now:
                schedule = _schedule.from_json(job.get("schedule"), zone)
                restore = _schedule.next_run(schedule, zone, now) if schedule else None
                if restore is None:
                    return _refuse("Cannot resume: review the schedule and choose a future run time.")
        stamp = now.isoformat()
        job.update(enabled=True, state="scheduled", paused_at=None, paused_reason=None,
                   next_run_at=stamp, manual_run_at=stamp, manual_run_restore_at=restore, manual_run_prompt=extra)
        if job.get(_SKIP_MISSED):
            job[_SKIP_MISSED] = None
        job.pop("pending_slot", None)
        jobs.put(job)
    return _dumps({"success": True, "job": summary.summary(_store.view(job)), "note": QUEUED_NOTE})


def _cancel(c: Call, job: JsonObject) -> str:
    """Stops the job's live run; its schedule is untouched."""
    live = executions.live_execution(c.store.cron_dir, ids.job_id(job["id"]))
    if live is None:
        outcome: JsonObject = {"success": True, "cancelled": False, "execution_id": None,
                                   "detail": "No run of this job is in flight — nothing to cancel."}
    else:
        executions.request_cancel(c.store.cron_dir, live, arguments.optional_text(c.a["reason"]))
        outcome = {"success": True, "cancelled": True, "execution_id": live.id, "status": live.status,
                   "pid": live.pid, "detail": "Cancel requested; the run stops at its next cancel check."}
    return _dumps({"job": summary.summary(job), **outcome})


def _update(c: Call, job: JsonObject, editor: OperatorOptions | None) -> str:
    updates = _update_mod.updates_for(c, job)
    if isinstance(updates, str):
        return _refuse(updates)
    if editor is not None:
        editor.apply(updates)
    if not updates:
        return _refuse("No updates provided.")
    effective = {**job, **updates}
    if blocked := arguments.inbox_for_script(bool(effective.get("no_agent")),
                                             arguments.deliver_param(effective.get("deliver")),
                                           arguments.deliver_param(effective.get("failure_deliver"))):
        return _refuse(blocked)
    key = ids.job_id(job["id"])
    merge = _update_mod.merger(c, key)

    def apply(raw: JsonObject, patch: JsonObject) -> JsonObject:
        merged = merge(raw, patch)
        # A combined edit and activation is one save. In particular, an expired one-shot must
        # refuse the entire operation, leaving the operator's previous instructions intact.
        if editor is not None and editor.enabled is not None:
            merged.update(_resume_updates(c, merged) if editor.enabled else _pause_updates(c, merged))
            merged.pop("pending_slot", None)
        return merged

    updated = c.change(key, updates, apply)
    result = {"success": True, "job": summary.summary(updated)}
    if notes := summary.guidance(updated, arguments.deliver_param(c.a["deliver"])):
        result["guidance"] = notes
    return _dumps(result)


_ACTIONS = {"remove": _remove, "run": _run, "run_now": _run, "trigger": _run,
            "pause": _pause, "resume": _resume, "cancel": _cancel}
