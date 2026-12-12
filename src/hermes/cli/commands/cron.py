"""`hermes cron`: list, create, edit, pause, resume, run, cancel, remove and runs, in `main`'s words.

Every change goes through the `cronjob` tool's handler (`hermes.tools.scheduling.tool.manage`), as `main`'s CLI
calls its tool, so the CLI, the model and the apps write `jobs.json` one way and report the same
errors. Output goes to stdout (errors too); exit 0 or 1. Colour only on a terminal.
"""

import json
import os
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.ids import JobId
    from hermes.core.json import JsonMapping
    from hermes.cron.ledger import Execution

RESET, DIM, RED, GREEN, YELLOW, BLUE, CYAN = ("\033[0m", "\033[2m", "\033[31m", "\033[32m", "\033[33m", "\033[34m",
                                              "\033[36m")
OVERDUE_GRACE = 15 * 60
_DELIVERY = {"delivered": ("delivered", GREEN), "failed": ("NOT delivered", RED),
             "queued": ("delivery pending", YELLOW), "not_configured": ("not delivered: no target", YELLOW),
             "suppressed": ("nothing sent", DIM), "suppressed_acked": ("notice withheld", DIM)}
_FIELDS = (("name", "name"), ("deliver", "deliver"), ("failure_deliver", "failure_deliver"), ("repeat", "repeat"),
           ("script", "script"), ("workdir", "workdir"), ("pinned", "pinned"), ("monitor_script", "monitor_script"),
           ("monitor_url", "monitor_url"), ("continuity", "continuity"), ("timezone", "timezone"),
           ("grace_minutes", "grace_minutes"), ("catch_up", "catch_up"), ("wrap_response", "wrap_response"))
_LEVELS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "false", "disabled"})
NO_UPDATES = "No updates provided."
_DETAILS = (("script", "  Script: {}"), ("monitor_script", "  Monitor: {} (agent runs only on output change)"),
            ("monitor_url", "  Monitor: {} (agent runs only on output change)"),
            ("no_agent", "  Mode: no-agent (script stdout delivered directly)"),
            ("continuity", "  Continuity: on (each run sees the previous run's output)"),
            ("timezone", "  Timezone: {} (schedule runs on this zone's wall clock)"),
            ("workdir", "  Workdir: {}"), ("interpreter", "  Python: {}"))


def _paint(text: str, *codes: str) -> str:
    if os.environ.get("NO_COLOR") is not None or os.environ.get("TERM") == "dumb" or not sys.stdout.isatty():
        return text
    return "".join(codes) + text + RESET


def _api(ctx: Context, **args: Any) -> dict[str, Any]:
    from hermes.core.config.store import ConfigStore
    from hermes.tools.registry.types import ConversationState, ToolContext
    from hermes.tools.scheduling.tool.manage import cronjob_manage

    config = ConfigStore(ctx.home.path).load(lookup=ctx.environ.get)
    tool = ToolContext(home=ctx.home, cwd=ctx.home.path, environ=ctx.environ, config=config, session_id="cli",
                       platform="cli", state=ConversationState(), async_delivery=False)
    return json.loads(cronjob_manage({k: v for k, v in args.items() if v is not None}, tool))


def _scheduler_ready(ctx: Context) -> bool:
    from hermes.tools.scheduling.tool.summary import scheduler_alive

    return scheduler_alive(ctx.home)


def _warn_not_ready(ctx: Context) -> None:
    if _scheduler_ready(ctx):
        return
    print(_paint(f"  ⚠  Scheduler is not ready for profile '{ctx.home.profile.name}': "
                 "no gateway serves it and no fresh ticker heartbeat.", YELLOW))
    print(_paint("     If no gateway is running: hermes gateway install\n"
                 "                    sudo hermes gateway install --system  # Linux servers\n"
                 "     Check status:  hermes cron status", DIM))


# --- list ------------------------------------------------------------------------------------------

def _latest(ctx: Context, job_ids: list[JobId]) -> dict[JobId, Execution]:
    """Each job's newest execution, read without creating the ledger."""
    path = ctx.home.path / "cron" / "executions.db"
    if not path.exists() or not job_ids:
        return {}
    from hermes.store.cron import open_executions

    ledger = open_executions(ctx.home.path)
    try:
        return {job_id: rows[0] for job_id in job_ids if (rows := ledger.history(job_id, 1))}
    finally:
        ledger.close()


def _lateness(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts = [(days, "d"), (hours, "h"), (minutes if not days else 0, "m")]
    return " ".join(f"{n}{unit}" for n, unit in parts if n) or "0m"


def _overdue(stamp: Any) -> float | None:
    if not isinstance(stamp, str):
        return None
    try:
        at = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    at = at if at.tzinfo else at.astimezone()
    return (datetime.now(UTC) - at).total_seconds()


def _next_row(job: Mapping[str, Any]) -> tuple[str, str]:
    stamp = job.get("next_run_at", "?")
    late = _overdue(stamp)
    if late is None or late <= OVERDUE_GRACE or not job.get("enabled", True) or job.get("state") in ("paused",
                                                                                                    "completed"):
        return "Next run", str(stamp)
    return "Overdue", _paint(f"{stamp}  ({_lateness(late)} ago — the job has not fired; is the scheduler running?)",
                             YELLOW)


def _short(text: Any, limit: int = 120) -> str:
    first = str(text or "").strip().splitlines()
    reason = " ".join(first[0].split()) if first else ""
    return (reason[: limit - 1] + "…") if len(reason) > limit else (reason or "no details")


def _fix_hint(job: Mapping[str, Any]) -> str:
    return (f"Check the target with `hermes cron status` or change it with "
            f"`hermes cron edit {job.get('id', '<id>')} --deliver <target>`.")


def _last_run(job: Mapping[str, Any]) -> str:
    status = job["last_status"]
    if status == "ok":
        return _paint("ok", GREEN)
    if status == "delivery_queued":
        return _paint("finished; delivery is still in progress", YELLOW)
    if status == "delivery_failed":
        return _paint(f"ran, but the result was not delivered ({_short(job.get('last_delivery_error'))}). "
                      f"{_fix_hint(job)}", YELLOW)
    shown = _paint(f"{status}: {job.get('last_error', '?')}", RED)
    streak = job.get("failure_streak")
    if isinstance(streak, int) and streak >= 2:
        shown += _paint(f"  ({streak} failures in a row)", RED)
    return shown


def _dispatch(dispatch: Any) -> str | None:
    if not isinstance(dispatch, dict):
        return None
    scheduled, actual, kind = (dispatch.get(k) for k in ("scheduled_at", "dispatched_at", "kind"))
    if not scheduled or not actual or not kind:
        return None
    if kind == "on_time":
        return _paint(f"on time (scheduled {scheduled})", DIM)
    label = {"catch_up": "catch-up after missed fire"}.get(kind, "late")
    try:
        late = _lateness(float(dispatch.get("lateness_seconds", 0)))
    except (TypeError, ValueError):
        late = "?"
    return _paint(f"⚠ {label}: ", YELLOW) + f"scheduled {scheduled}, ran {actual} " + _paint(f"({late} late)", YELLOW)


def _rows(job: Mapping[str, Any], latest: Execution | None) -> list[tuple[str, str]]:
    stored_repeat = job.get("repeat")
    repeat: Mapping[str, Any] = stored_repeat if isinstance(stored_repeat, dict) else {}
    times = repeat.get("times")
    deliver = job.get("deliver") or ["local"]
    skills = job.get("skills") or ([job["skill"]] if job.get("skill") else [])
    monitor = job.get("monitor_script") or job.get("monitor_url")
    stored_state = job.get("monitor_state")
    state: Mapping[str, Any] = stored_state if isinstance(stored_state, dict) else {}
    optional = [
        ("Skills", ", ".join(map(str, skills))), ("Script", job.get("script")),
        ("Monitor", f"{monitor} (agent runs only on output change)" if monitor else ""),
        ("Changed", state.get("last_changed_at") if monitor else ""),
        ("Mode", _paint("no-agent", DIM) + " (script stdout delivered directly)" if job.get("no_agent") else ""),
        ("Timezone", job.get("timezone")),
        ("Grace", f"{job['grace_minutes']} min" if job.get("grace_minutes") is not None else ""),
        ("Workdir", job.get("workdir")), ("Python", job.get("interpreter")),
        ("Last run", f"{job.get('last_run_at', '?')}  {_last_run(job)}" if job.get("last_status") else ""),
        ("Dispatch", _dispatch(job.get("last_dispatch"))),
        ("Execution", f"{latest.status.value}  {latest.id}" if latest is not None else "")]
    return [("Name", job.get("name", "(unnamed)")), ("Schedule", job.get("schedule_display", "?")),
            ("Repeat", f"{repeat.get('completed', 0)}/{times}" if times else "∞"), _next_row(job),
            ("Deliver", deliver if isinstance(deliver, str) else ", ".join(map(str, deliver)))] + \
        [(label, str(value)) for label, value in optional if value]


def _warnings(job: Mapping[str, Any]) -> list[str]:
    lines = []
    if queued := job.get("last_delivery_queued"):
        lines.append(f"Delivery still in progress (the result was handed off but not confirmed yet): {queued}")
    if job.get("last_delivery_error"):
        lines.append(f"{_paint('⚠ The result was not delivered:', YELLOW)} {_short(job['last_delivery_error'])}. "
                     f"{_fix_hint(job)}")
    if unverified := job.get("last_delivery_unverified"):
        shown = ", ".join(map(str, unverified)) if isinstance(unverified, list) else str(unverified)
        lines.append(f"{_paint('⚠ Delivery UNVERIFIED:', YELLOW)} adapter acked {shown} without "
                     "message_id/raw_response")
    fire = job.get("last_fire_error")
    if isinstance(fire, dict) and fire.get("detail"):
        lines.append(_paint(f"⚠ missed scheduled fire at {fire.get('at', '?')}: {_short(fire['detail'])}. The "
                            "messaging gateway was unreachable. Run `hermes gateway restart`, then "
                            f"`hermes cron run {job.get('id', '<id>')}` to run it now.", RED))
    failure = job.get("last_failure")
    if isinstance(failure, dict) and failure.get("detail"):
        recovered = str(job.get("last_status") or "") in ("ok", "delivery_queued")
        lines.append(_paint(f"⚠ Last failure at {failure.get('at', '?')}: {_short(failure['detail'])}"
                            + (" — recovered since" if recovered else ""), YELLOW if recovered else RED))
    return lines


def cron_list(ctx: Context) -> int:
    from hermes.cron.record import decode_all
    from hermes.tools.scheduling.jobs import Store, StoreError, view

    try:
        entries = Store(ctx.home, lambda: datetime.now(UTC)).read().entries
    except StoreError as error:
        print(_paint(str(error), RED))
        return 1
    # Which entries cannot run, and which fields were ignored, does not depend on the profile's zone
    # (it only places offset-less times): UTC spares the listing the config read.
    loaded = decode_all(entries, UTC)
    unreadable = {u.index: u for u in loaded.unreadable}
    problems = {job_id: job.problems for job_id, job in loaded.jobs.items() if job.problems}
    jobs = [view(r) for i, r in enumerate(entries) if isinstance(r, dict) and i not in unreadable]
    if not getattr(ctx.args, "all", False):
        jobs = [j for j in jobs if j.get("enabled", True) or j["state"] == "paused"]
    profile = ctx.home.profile.name
    if not jobs and not unreadable:
        print(_paint(f"No scheduled jobs in profile '{profile}'.\n"
                     "Create one with 'hermes cron create ...' or the /cron command in chat.", DIM))
        return 0
    print()
    rule = "─" * 73
    for line in (f"┌{rule}┐", "│" + " " * 25 + f"Scheduled Jobs (profile: {profile})".ljust(48) + "│", f"└{rule}┘"):
        print(_paint(line, CYAN))
    print()
    visible = {j["id"] for j in jobs}
    latest = _latest(ctx, [key for key in loaded.jobs if key in visible])
    for job in jobs:
        badge = {"paused": ("[paused]", YELLOW), "completed": ("[completed]", BLUE)}.get(job["state"]) or (
            ("[active]", GREEN) if job.get("enabled", True) else ("[disabled]", RED))
        print(f"  {_paint(str(job['id']), YELLOW)} {_paint(*badge)}")
        for label, value in _rows(job, latest.get(job["id"])):
            print(f"    {label + ':':<11}{value}")
        for line in _warnings(job):
            print(f"    {line}")
        for problem in problems.get(job["id"], ()):
            print(f"    {_paint('⚠ jobs.json:', YELLOW)} {problem}")
        print()
    for bad in unreadable.values():
        print(f"  {_paint(bad.id or f'entry {bad.index + 1}', YELLOW)} {_paint('[unreadable]', RED)}")
        print(f"    {_paint('Not scheduled:', RED)} {bad}. Fix the entry in {ctx.home.path / 'cron' / 'jobs.json'} "
              "or remove it with `hermes cron remove`.")
        print()
    _warn_not_ready(ctx)
    return 0


# --- changes ---------------------------------------------------------------------------------------

def _skills(single: Any, many: Any) -> list[str] | None:
    if many is None and single is None:
        return None
    out: list[str] = []
    for item in list(many) if many is not None else [single]:
        text = str(item or "").strip()
        if text and text not in out:
            out.append(text)
    return out


def _fields(args: Any) -> dict[str, Any]:
    return {key: getattr(args, attr, None) for key, attr in _FIELDS}


def _pins(args: Any) -> dict[str, Any]:
    """The user-owned fields the model's tool never sets (model, provider, reasoning effort,
    interpreter), as `main` normalizes them; None removes. ValueError names a bad level."""
    out: dict[str, Any] = {}
    if (model := getattr(args, "model", None)) is not None:
        out["model"] = model.strip() or None
    if (provider := getattr(args, "model_provider", None)) is not None:
        out["provider"] = provider.strip().lower() or None
    if (effort := getattr(args, "reasoning_effort", None)) is not None:
        level = effort.strip().lower()
        if level and level not in _LEVELS:
            raise ValueError(f"Invalid reasoning_effort {effort!r}. Valid levels: none, minimal, low, medium, high, "
                             "xhigh, max, ultra (empty string clears the override).")
        out["reasoning_effort"] = ("none" if level in ("false", "disabled") else level) or None
    if (interpreter := getattr(args, "interpreter", None)) is not None:
        out["interpreter"] = interpreter.strip() or None
    return out


def _apply_pins(ctx: Context, job_id: str, pins: Mapping[str, Any]) -> dict[str, Any] | None:
    from hermes.tools.scheduling.jobs import Store

    if not pins:
        return None
    with Store(ctx.home, lambda: datetime.now(UTC)).editing() as entries:
        record = entries.find(job_id)
        if record is None:
            return None
        changed = {**record, **{k: v for k, v in pins.items() if v is not None or k in ("model", "provider")}}
        for key in ("reasoning_effort", "interpreter"):
            if key in pins and pins[key] is None:
                changed.pop(key, None)
        entries.put(changed)
        return changed


def _details(job: Mapping[str, Any]) -> None:
    for key, template in _DETAILS:
        if job.get(key):
            print(template.format(job[key]))


def cron_create(ctx: Context) -> int:
    a = ctx.args
    try:
        pins = _pins(a)
    except ValueError as error:
        print(_paint(f"Failed to create job: {error}", RED))
        return 1
    paused = {"paused": a.paused, "paused_reason": getattr(a, "paused_reason", None)} \
        if getattr(a, "paused", False) or getattr(a, "paused_reason", None) is not None else {}
    result = _api(ctx, action="create", schedule=a.schedule, prompt=a.prompt, skill=getattr(a, "skill", None),
                  skills=_skills(getattr(a, "skill", None), getattr(a, "skills", None)),
                  no_agent=getattr(a, "no_agent", False) or None, **paused, **_fields(a))
    if not result.get("success"):
        print(_paint(f"Failed to create job: {result.get('error', 'unknown error')}", RED))
        return 1
    _apply_pins(ctx, result["job_id"], pins)
    print(_paint(f"Created job: {result['job_id']}", GREEN))
    print(f"  Name: {result['name']}\n  Schedule: {result['schedule']}")
    if result.get("skills"):
        print(f"  Skills: {', '.join(result['skills'])}")
    _details(result.get("job", {}))
    if not result.get("job", {}).get("enabled", True):
        print("  Created PAUSED — resume to schedule, or explicitly run now.")
    else:
        print(f"  Next run: {result['next_run_at']}")
    _warn_not_ready(ctx)
    return 0


def cron_edit(ctx: Context) -> int:
    from hermes.tools.scheduling.jobs import AmbiguousReference, Store, skills

    a = ctx.args
    try:
        job = Store(ctx.home, lambda: datetime.now(UTC)).read().resolve(a.job_id)
    except AmbiguousReference as error:
        print(_paint(str(error), RED))
        for match in error.matches:
            print(f"  {match['id']}  (name: {match.get('name')!r})")
        return 1
    if job is None:
        print(_paint(f"Job not found: {a.job_id}", RED))
        return 1
    stored = job.get("skills")
    existing = list(stored) if isinstance(stored, list) else ([job["skill"]] if job.get("skill") else [])
    replacing = _skills(getattr(a, "skill", None), getattr(a, "skills", None))
    adding = _skills(None, getattr(a, "add_skills", None)) or []
    removing = set(_skills(None, getattr(a, "remove_skills", None)) or [])
    final = None
    if getattr(a, "clear_skills", False):
        final = []
    elif replacing is not None:
        final = replacing
    elif adding or removing:
        final = [s for s in existing if s not in removing]
        final += [s for s in adding if s not in final]
    try:
        pins = _pins(a)
    except ValueError as error:
        print(_paint(f"Failed to update job: {error}", RED))
        return 1
    result = _api(ctx, action="update", job_id=a.job_id, schedule=getattr(a, "schedule", None),
                  prompt=getattr(a, "prompt", None), skills=final, no_agent=getattr(a, "no_agent", None), **_fields(a))
    if not result.get("success") and not (pins and result.get("error") == NO_UPDATES):
        print(_paint(f"Failed to update job: {result.get('error', 'unknown error')}", RED))
        return 1
    pinned = _apply_pins(ctx, str(job["id"]), pins)
    if result.get("success"):
        updated = result["job"]
    else:
        from hermes.tools.scheduling.jobs import view
        from hermes.tools.scheduling.tool.summary import summary

        updated = summary(view(pinned or job))
    print(_paint(f"Updated job: {updated['job_id']}", GREEN))
    print(f"  Name: {updated['name']}\n  Schedule: {updated['schedule']}")
    names = skills(updated.get("skill"), updated.get("skills"))
    print(f"  Skills: {', '.join(names) or 'none'}")
    _details(updated)
    return 0


def _outcome(job: Mapping[str, Any]) -> str:
    if job.get("executed"):
        return f"Ran now: {'succeeded' if job.get('execution_success') else 'failed'}."
    return job.get("execution_skipped") or "It will run on the next scheduler tick."


def _action(ctx: Context, action: str, verb: str) -> int:
    job_id = ctx.args.job_id
    result = _api(ctx, action=action, job_id=job_id)
    if not result.get("success"):
        print(_paint(f"Failed to {action} job: {result.get('error', 'unknown error')}", RED))
        return 1
    job = result.get("job") or result.get("removed_job") or {}
    print(_paint(f"{verb} job: {job.get('name', job_id)} ({job_id})", GREEN))
    if action in ("resume", "run") and job.get("next_run_at"):
        print(f"  Next run: {job['next_run_at']}")
    if action == "run":
        print(f"  {_outcome(job)}")
    return 0


def cron_pause(ctx: Context) -> int:
    return _action(ctx, "pause", "Paused")


def cron_resume(ctx: Context) -> int:
    a = ctx.args
    if getattr(a, "run_at", None) and getattr(a, "run_now", False):
        print(_paint("Use exactly one of --at or --run-now.", RED))
        return 1
    if getattr(a, "run_at", None) or getattr(a, "run_now", False):
        return _rearm(ctx, a.job_id, getattr(a, "run_at", None))
    return _action(ctx, "resume", "Resumed")


REARM_RECURRING = "Cannot re-arm recurring jobs: re-arm is one-shot-only; use plain resume or cron run."
ONESHOT_GRACE = 120.0


def _rearm(ctx: Context, ref: str, run_at: str | None) -> int:
    """`resume --at <time>` / `--run-now`: a one-shot gets a new instant and runs again, as `main`'s
    `rearm_oneshot` does (its repeat count starts over; a recurring job is refused)."""
    from hermes.core import ids
    from hermes.core.clock import Instant
    from hermes.tools.scheduling import schedule
    from hermes.tools.scheduling.jobs import AmbiguousReference, Store
    from hermes.tools.scheduling.runs import job_zone
    from hermes.tools.scheduling.tool.executions import live_execution

    store = Store(ctx.home, lambda: datetime.now(_zone(ctx)))
    try:
        with store.editing() as entries:
            job = entries.resolve(ref)
            if job is None:
                print(_paint(f"Job not found: {ref}", RED))
                return 1
            zone = job_zone(job, _zone(ctx))
            now = Instant.now()
            parsed = schedule.parse(run_at or now.at(zone).isoformat(), zone, now)
            stored_schedule = job.get("schedule")
            stored_kind = stored_schedule.get("kind") if isinstance(stored_schedule, dict) else None
            if not isinstance(parsed, schedule.Once) or stored_kind != "once":
                raise ValueError(REARM_RECURRING)
            if now - parsed.at > ONESHOT_GRACE:
                raise ValueError(f"Requested one-shot time {parsed.run_at} is more than {int(ONESHOT_GRACE)}s in "
                                 "the past and cannot be scheduled.")
            if live_execution(store.cron_dir, ids.job_id(job["id"])) is not None:
                raise ValueError("Cannot re-arm one-shot over a live run claim.")
            stored_repeat = job.get("repeat")
            repeat = {**(stored_repeat if isinstance(stored_repeat, dict) else {}), "completed": 0}
            rearmed = {**job, "schedule": schedule.to_stored(parsed), "schedule_display": parsed.display,
                       "repeat": repeat, "run_claim": None, "fire_claim": None, "enabled": True,
                       "state": "scheduled", "paused_at": None, "paused_reason": None, "next_run_at": parsed.run_at}
            rearmed.pop("skip_missed_on_resume", None)
            entries.put(rearmed)
    except (AmbiguousReference, ValueError) as error:
        print(_paint(f"Failed to re-arm job: {error}", RED))
        return 1
    print(_paint(f"Re-armed job: {rearmed.get('name', ref)} ({ref})", GREEN) + f"\n  Next run: {parsed.run_at}")
    return 0


def cron_run(ctx: Context) -> int:
    return _action(ctx, "run", "Triggered")


def cron_remove(ctx: Context) -> int:
    return _action(ctx, "remove", "Removed")


def cron_cancel(ctx: Context) -> int:
    a = ctx.args
    result = _api(ctx, action="cancel", job_id=a.job_id, reason=getattr(a, "reason", None))
    if not result.get("success"):
        print(_paint(f"Failed to cancel run: {result.get('error', 'unknown error')}", RED))
        return 1
    job = result.get("job") or {}
    label = f"{job.get('name', a.job_id)} ({a.job_id})"
    if not result.get("cancelled"):
        print(_paint(f"Nothing to cancel for {label}", YELLOW))
        return 0
    print(_paint(f"Cancel requested for {label}", GREEN))
    print(f"  Execution: {result['execution_id']} (pid {result.get('pid')})")
    print(f"  {result.get('detail', '')}")
    return 0


def cron_runs(ctx: Context) -> int:
    """`main` takes the job id literally here (no name lookup)."""
    path = ctx.home.path / "cron" / "executions.db"
    limit = max(1, min(500, int(getattr(ctx.args, "limit", 20) or 20)))
    rows: list[Execution] = []
    if path.exists():
        from hermes.store.cron import open_executions

        ledger = open_executions(ctx.home.path)
        try:
            rows = ledger.history(getattr(ctx.args, "job_id", None), limit)
        finally:
            ledger.close()
    if not rows:
        print("No cron execution attempts recorded.")
        return 0
    zone = _zone(ctx)
    for row in rows:
        label, tone = _DELIVERY.get(row.delivery or "", (row.delivery or "-", DIM))
        shown = _paint(label, tone) if row.delivery else "-"
        print(f"{row.id}  {row.status.value:<9}  delivery={shown}  job={row.job_id}  source={row.source}  "
              f"{row.claimed_at.at(zone).isoformat()}")
        if row.error:
            print(f"    {row.error}")
    return 0


def cron_notepad(ctx: Context) -> int:
    """`main` takes the job id literally here (no name lookup)."""
    from hermes.cron import notepad

    a = ctx.args
    job_id = str(getattr(a, "job_id", "") or "")
    action = getattr(a, "notepad_action", None) or "list"
    key, value = getattr(a, "key", None), getattr(a, "value", None)
    path = ctx.home.path / "cron" / "notepad.db"
    if not job_id:
        print(_paint("A job ID is required.", RED))
        return 1
    try:
        if action not in ("set", "get", "delete"):
            found = notepad.notes(path, job_id)
            if not found:
                print(_paint(f"Notepad for job {job_id} is empty.", DIM))
            for note in found:
                print(f"  {_paint(note.key, YELLOW)} = {note.value}\n    {_paint('updated: ' + note.updated_at, DIM)}")
            return 0
        if key is None or (action == "set" and value is None):
            usage = "set <key> <value>" if action == "set" else f"{action} <key>"
            print(_paint(f"Usage: hermes cron notepad <job_id> {usage}", RED))
            return 1
        if action == "set":
            notepad.put(path, job_id, str(key), str(value), datetime.now(_zone(ctx)).isoformat())
            print(_paint(f"Set notepad key '{key}' for job {job_id}.", GREEN))
            return 0
        if action == "get":
            if (stored := notepad.get(path, job_id, key)) is not None:
                print(stored)
                return 0
        elif notepad.delete(path, job_id, key):
            print(_paint(f"Deleted notepad key '{key}' for job {job_id}.", GREEN))
            return 0
        print(_paint(f"No notepad key '{key}' for job {job_id}.", YELLOW))
        return 1
    except ValueError as error:
        print(_paint(f"Notepad error: {error}", RED))
        return 1


FRESH = 3 * 60 + 20   # `main`: a heartbeat older than three ticks and a margin means a stalled ticker


def _marker_age(ctx: Context, name: str) -> tuple[float, int | None] | None:
    try:
        parts = (ctx.home.path / "cron" / name).read_text(encoding="utf-8-sig").split()
        return datetime.now(UTC).timestamp() - float(parts[0]), int(parts[1]) if len(parts) > 1 else None
    except (OSError, ValueError, IndexError):
        return None


def cron_status(ctx: Context) -> int:
    """Whether a scheduler serves this profile (a live gateway, proven by its fresh heartbeat), and
    the active jobs' next run."""
    from hermes.tools.scheduling.jobs import Store, StoreError, view

    profile = ctx.home.profile.name
    print()
    try:
        jobs = [view(r) for r in Store(ctx.home, lambda: datetime.now(UTC)).read().records()]
    except StoreError as error:
        print(_paint(f"  {error}", RED))
        jobs = []
    beat, success = _marker_age(ctx, "ticker_heartbeat"), _marker_age(ctx, "ticker_last_success")
    if _scheduler_ready(ctx) and beat is not None and beat[0] <= FRESH:
        pid = beat[1]
        if pid is not None:
            print(f"  Scheduler host: the host gateway (PID {pid}) serving profiles {profile}")
        if success is None or success[0] > FRESH:
            print(_paint("⚠ Gateway and cron ticker are running, but no tick has succeeded "
                         f"{'in ' + str(int(success[0])) + 's' if success else 'yet'} — ticks may be failing.", YELLOW))
            print("  Check the gateway log for 'Cron tick error'.")
        else:
            print(_paint("✓ Gateway is running — cron jobs will fire automatically", GREEN))
            if pid is not None:
                print(f"  PID: {pid}")
            print(f"  Ticker heartbeat: {int(beat[0])}s ago")
    else:
        print(_paint(f"✗ No scheduler is serving profile '{profile}' — its cron jobs will NOT fire", RED))
        if beat is not None and beat[0] > FRESH:
            print(_paint(f"  Scheduler last ticked {_lateness(beat[0])} ago — jobs that came due since then have "
                         "not fired.", YELLOW))
        print("\n  Start the ONE host gateway (it multiplexes every profile, this one included):\n"
              "    hermes --profile default gateway install   # user service\n"
              "    sudo hermes --profile default gateway install --system  # Linux servers: boot-time service\n"
              "    hermes --profile default gateway run       # Or run in foreground")
        if profile not in ("default", "custom"):
            print("\n  It serves this profile automatically. If a per-profile service or gateway\n"
                  "  from an older release is still installed, fold it in (preflight + dry run):\n"
                  "      hermes --profile default gateway migrate --multiplex --dry-run\n"
                  "      hermes --profile default gateway migrate --multiplex\n"
                  "  Check: hermes cron status from this profile should show its ticker heartbeat.\n")
    print()
    _summary([j for j in jobs if j.get("enabled", True)])
    print()
    return 0


def _summary(jobs: list[dict[str, Any]]) -> None:
    if not jobs:
        print("  No active jobs")
        return
    print(f"  {len(jobs)} active job(s)")
    stamps = [(late, j["next_run_at"]) for j in jobs if (late := _overdue(j.get("next_run_at"))) is not None]
    if stamps:
        late, earliest = max(stamps, key=lambda item: item[0])
        if late > OVERDUE_GRACE:
            print(_paint(f"  ⚠ Next run {earliest} is OVERDUE — passed {_lateness(late)} ago but the job has not "
                         "fired (is the scheduler running?)", YELLOW))
        else:
            print(f"  Next run: {earliest}")
    late_jobs = [j for j in jobs if isinstance(j.get("last_dispatch"), dict)
                 and j["last_dispatch"].get("kind") in ("late", "catch_up")]
    if late_jobs:
        print()
        print(_paint(f"  ⚠ {len(late_jobs)} job(s) last fired late:", YELLOW))
        for j in late_jobs:
            d = j["last_dispatch"]
            label = {"catch_up": "catch-up after missed fire"}.get(d.get("kind"), "late")
            try:
                late_by = _lateness(float(d.get("lateness_seconds", 0)))
            except (TypeError, ValueError):
                late_by = "?"
            print(f"    {j.get('id', '?')}  {j.get('name', '(unnamed)')}: {label}, scheduled "
                  f"{d.get('scheduled_at', '?')}, ran {d.get('dispatched_at', '?')} " + _paint(f"({late_by} late)",
                                                                                                YELLOW))


# --- failures: incidents, doctor, tick ------------------------------------------------------------------


def cron_incidents(ctx: Context) -> int:
    """`main`'s incident list (newest first) and `ack`, in its words (`hermes_cli/cron.py:390-433`)."""
    from hermes.core.clock import Instant
    from hermes.store.cron import IncidentId, Incidents, IncidentState, open_executions

    action = getattr(ctx.args, "incident_action", None) or "list"
    ledger = open_executions(ctx.home.path)
    try:
        incidents = Incidents(ledger.db)
        if action == "ack":
            key = getattr(ctx.args, "incident_id", None)
            if not key:
                print(_paint("✗ Incident ID required: hermes cron incidents ack <incident_id>", RED))
                return 1
            if incidents.ack(IncidentId(key), Instant.now()):
                print(_paint(f"✓ Incident {key} acknowledged (closed).", GREEN))
            else:
                print(f"Incident {key} not found or already closed.")
            return 0
        state = getattr(ctx.args, "state", None)
        found = incidents.find(None, IncidentState(state) if state else None)
    finally:
        ledger.close()
    if not found:
        print(_paint("No cron failure incidents recorded.", DIM))
        if state:
            print(_paint(f"  (filtered by state '{state}')", DIM))
        return 0
    print()
    rule = "─" * 73
    for line in (f"┌{rule}┐", "│" + " " * 25 + "Cron Failure Incidents".ljust(48) + "│", f"└{rule}┘"):
        print(_paint(line, CYAN))
    print()
    for incident in found:
        error = " ".join(incident.error.split())
        error = error if len(error) <= 160 else error[:157] + "..."
        print(f"  {_paint(incident.id, YELLOW)}  {incident.state.value}")
        rows = (("Job", incident.job_id), ("Type", incident.failure_type),
                ("First seen", incident.first_seen.isoformat()), ("Last seen", incident.last_seen.isoformat()),
                ("Error", error), *((("Output", incident.output_file),) if incident.output_file else ()))
        for label, value in rows:
            print(f"    {label + ':':<12}{value}")
        print()
    print(_paint(f"  {len(found)} incident(s)  |  ack one with: hermes cron incidents ack <id>", DIM))
    return 0


def _doctor_findings(ctx: Context, job: JsonMapping, problems: list[str]) -> list[str]:
    from hermes.tools.scheduling.runs import job_zone

    found = list(problems)
    status = str(job.get("last_status") or "")
    if status and status not in ("ok", "delivery_failed", "delivery_queued"):
        found.append(f"last run failed: {job.get('last_error') or 'unknown error'}")
    if error := job.get("last_delivery_error"):
        reason = " ".join(str(error).splitlines()[0].split()) if str(error).strip() else ""
        reason = reason if len(reason) <= 120 else reason[:119] + "…"
        found.append(f"last run finished but the result was not delivered ({reason}). Check the target with "
                     f"`hermes cron status` or change it with `hermes cron edit {job['id']} --deliver <target>`.")
    unverified = job.get("last_delivery_unverified")
    if unverified:
        shown = ", ".join(map(str, unverified)) if isinstance(unverified, list) else str(unverified)
        found.append(f"last delivery unverified (adapter acked without evidence): {shown}")
    dispatch = job.get("last_dispatch")
    if isinstance(dispatch, dict) and dispatch.get("kind") in ("late", "catch_up"):
        label = "catch-up after missed fire" if dispatch.get("kind") == "catch_up" else "late"
        try:
            late_by = _lateness(float(str(dispatch.get("lateness_seconds", 0))))
        except ValueError:
            late_by = "?"
        found.append(f"last fire was {label} (scheduled {dispatch.get('scheduled_at', '?')}, {late_by} late). This "
                     "warning clears at the next on-time fire.")
    fire = job.get("last_fire_error")
    if isinstance(fire, dict) and fire.get("detail"):
        found.append(f"missed scheduled fire at {fire.get('at', '?')}: {_short(fire['detail'])}. The messaging "
                     "gateway was unreachable. Run `hermes gateway restart`, then "
                     f"`hermes cron run {job['id']}` to run it now.")
    if job.get("state") not in ("paused", "completed") and job.get("enabled", True):
        late = _overdue(job.get("next_run_at"))
        if not job.get("next_run_at"):
            found.append("active job has no next_run_at")
        elif late is not None and late > OVERDUE_GRACE:
            shown = f"{late / 3600:.1f}h" if late >= 3600 else f"{int(late // 60)}m"
            found.append(f"next_run_at is {shown} overdue — job is not firing (is the scheduler running?)")
    workdir = job.get("workdir")
    if isinstance(workdir, str) and workdir and not os.path.isdir(workdir):
        found.append(f"workdir not found: {workdir}")
    zone = job.get("timezone")
    if isinstance(zone, str) and zone.strip() and job_zone(dict(job), UTC) is UTC and zone.strip() != "UTC":
        found.append(f"timezone {zone!r} is not a valid IANA zone; the job falls back to the profile timezone")
    return found


def cron_doctor(ctx: Context) -> int:
    """`main`'s health checks over the active jobs, plus every entry the scheduler will not run and
    every field it had to ignore (`record.decode`)."""
    from hermes.cron.record import decode_all
    from hermes.tools.scheduling.jobs import Store, StoreError, view

    try:
        entries = Store(ctx.home, lambda: datetime.now(UTC)).read().entries
    except StoreError as error:
        print(_paint(str(error), RED))
        return 1
    loaded = decode_all(entries, _zone(ctx))
    unreadable = {u.index: u for u in loaded.unreadable}
    report: list[tuple[str, list[str]]] = []
    active = 0
    for index, entry in enumerate(entries):
        if index in unreadable:
            bad = unreadable[index]
            report.append((f"{bad.id or f'entry {index + 1}'} (unreadable)", [f"not scheduled: {bad}"]))
            continue
        if not isinstance(entry, dict):
            continue
        job = view(entry)
        if not job.get("enabled", True) or job.get("state") in ("paused", "completed"):
            continue
        active += 1
        decoded = loaded.jobs.get(str(job["id"]))
        found = _doctor_findings(ctx, job, [f"jobs.json: {p}" for p in (decoded.problems if decoded else ())])
        if found:
            report.append((f"{job['id']} {job.get('name', '')}", found))
    if not report:
        print(_paint("✓ Cron doctor found no issues", GREEN))
        print(f"  Checked {active} active job(s)." if active else "  No active jobs configured.")
        return 0
    count = sum(len(found) for _, found in report)
    print(_paint(f"Cron doctor found {count} issue(s) across {len(report)} job(s):", YELLOW))
    print()
    for label, found in report:
        print(f"  {label}")
        for line in found:
            print(f"    - {line}")
    print("\nReview the findings above, then run `hermes cron doctor` again.")
    return 1


def cron_tick(ctx: Context) -> int:
    """One scheduler pass and exit, waiting for what it fired. As `main`'s headless tick, an agent job
    is not fired without a gateway serving this profile (it runs at the gateway's next tick); script
    jobs run here."""
    from hermes.core.config.store import ConfigStore
    from hermes.cron.host import serve_once

    tree = ConfigStore(ctx.home.path).load(lookup=ctx.environ.get).to_dict()
    try:
        serve_once(ctx.home, ctx.environ, tree, agent_jobs=_scheduler_ready(ctx))
    except OSError as error:
        print(_paint(f"✗ Cron tick failed: {error}", RED))
        print("  Check `hermes cron status` and the gateway log for details.")
        return 1
    return 0


def _zone(ctx: Context) -> Any:
    from hermes.core import clock
    from hermes.core.config.store import ConfigStore

    named = ctx.environ.get("HERMES_TIMEZONE") or ConfigStore(ctx.home.path).load(lookup=ctx.environ.get).get(
        "timezone")
    return clock.zone_or_host(named if isinstance(named, str) else None, environ=ctx.environ)[0]


def main(ctx: Context) -> int:
    from hermes.cli.context import NotBuilt

    command = getattr(ctx.args, "cron_command", None) or "list"
    handler = {"list": cron_list, "create": cron_create, "add": cron_create, "edit": cron_edit,
               "pause": cron_pause, "resume": cron_resume, "run": cron_run, "remove": cron_remove,
               "rm": cron_remove, "delete": cron_remove, "cancel": cron_cancel, "runs": cron_runs,
               "history": cron_runs, "notepad": cron_notepad, "status": cron_status, "incidents": cron_incidents,
               "doctor": cron_doctor, "tick": cron_tick}.get(command)
    if handler is None:
        raise NotBuilt(f"hermes cron {command}")
    return handler(ctx)
