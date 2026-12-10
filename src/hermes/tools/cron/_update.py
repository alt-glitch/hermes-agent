"""`update`: the changes a call asks for, checked field by field in `main`'s order (the first
failing field is the answer), then merged into the stored record under the lock."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from hermes.tools.cron import _checks, _scan, _schedule, _store
from hermes.tools.cron._call import Call, align_skills, guard_terminal
from hermes.tools.cron._schedule import Schedule

Updates = dict[str, Any]
_MODE_KEYS = frozenset({"monitor_script", "monitor_url", "no_agent", "script"})
_PAYLOAD_KEYS = frozenset({"prompt", "script", "skill", "skills", "no_agent"})
EMPTY_PAYLOAD = ("Cron job has nothing to run: the prompt is blank and no script or skill(s) are set. Provide a "
                 "prompt, a script, or at least one skill.")


def _pick(updates: Updates, job: dict[str, Any], key: str) -> Any:
    return updates[key] if key in updates else job.get(key)


def _core(c: Call, job: dict[str, Any], u: Updates) -> str | None:
    a = c.a
    if a["prompt"] is not None:
        if blocked := _scan.scan_prompt(str(a["prompt"])):
            return blocked
        u["prompt"] = a["prompt"]
    if a["name"] is not None and str(a["name"]).strip():  # a blank name is no change, not a clear
        u["name"] = a["name"]
    if a["deliver"] is not None:
        deliver = _checks.deliver_param(a["deliver"])
        if refused := _checks.bot_chat(deliver, c.ctx.home):
            return refused
        u["deliver"] = c.session_deliver(deliver)
    if a["failure_deliver"] is not None:  # '' clears: failures follow deliver again
        failure = _checks.deliver_param(a["failure_deliver"])
        if failure and (refused := _checks.bot_chat(failure, c.ctx.home)):
            return refused
        u["failure_deliver"] = c.session_deliver(failure) if failure else None
    if a["catch_up"] is not None:
        u["catch_up"] = a["catch_up"]
    if a["wrap_response"] is not None:
        u["wrap_response"] = c.wrap_response()
    if a["skills"] is not None or a["skill"] is not None:
        u["skills"] = names = _store.skills(a["skill"], a["skills"])
        u["skill"] = names[0] if names else None
    if a["pinned"] is not None:
        u["pinned"] = bool(a["pinned"])
    return None


def _scripts(c: Call, job: dict[str, Any], u: Updates) -> str | None:
    """'' clears a script or monitor source."""
    for key in ("script", "monitor_script"):
        if (value := c.a[key]) is not None:
            if value and (refused := _checks.script_path(str(value), c.ctx.home)):
                return refused
            u[key] = _checks.optional_text(value) if value else None
    if (url := c.a["monitor_url"]) is not None:
        u["monitor_url"] = _checks.optional_text(url) if url else None
    if (c.a["monitor_script"] is not None or url is not None) and _pick(u, job, "monitor_script") \
            and _pick(u, job, "monitor_url"):
        return "monitor_script and monitor_url are mutually exclusive — clear one before setting the other."
    return None


def _context(c: Call, job: dict[str, Any], u: Updates) -> str | None:
    """[] clears; `continuity` adds or drops `self`; every other ref must exist."""
    refs, continuity = c.a["context_from"], c.a["continuity"]
    if refs is None and continuity is None:
        return None
    stored = job.get("context_from")
    refs = _checks.str_list(refs if refs is not None else list(stored) if isinstance(stored, list) else stored)
    if continuity is not None:
        refs = _checks.continuity(refs, bool(continuity)) or []
    if refs and (missing := c.missing_ref(refs)):
        return missing
    u["context_from"] = refs or None
    return None


def _run_fields(c: Call, job: dict[str, Any], u: Updates) -> str | None:
    a = c.a
    if a["enabled_toolsets"] is not None:
        u["enabled_toolsets"] = a["enabled_toolsets"]  # [] stays an explicit empty allowlist
    if a["attach_to_session"] is not None:
        u["attach_to_session"] = bool(a["attach_to_session"])
    if a["workdir"] is not None:
        u["workdir"] = _checks.optional_text(a["workdir"])
    if a["no_agent"] is not None:
        if a["no_agent"] and not _pick(u, job, "script"):
            return ("Cannot set no_agent=True on a job without a script. Set `script` in the same update, or on the "
                    "job first.")
        u["no_agent"] = bool(a["no_agent"])
    if a["repeat"] is not None:
        u["repeat"] = {**_store.repeat(job), "times": _checks.repeat_times(a["repeat"])}
    if a["timezone"] is not None:
        u["timezone"] = _checks.optional_text(a["timezone"]) or ""
    if (grace := a["grace_minutes"]) is not None:
        u["grace_minutes"] = None if isinstance(grace, str) and not grace.strip() else grace
        schedule = _pick(u, job, "schedule")
        if _pick(u, job, "grace_minutes") is not None and (schedule or {}).get("kind") != "cron":
            return "grace_minutes only applies to cron schedules."
    if a["schedule"] is not None:
        parsed = _schedule.parse(str(a["schedule"]), c.job_zone(_pick(u, job, "timezone")), c.now())
        u["schedule"], u["schedule_display"] = parsed.to_json(), parsed.display
        if job.get("state") != "paused":
            u["state"], u["enabled"] = "scheduled", True
    return None


def updates_for(c: Call, job: dict[str, Any]) -> Updates | str:
    """The changes, or the refusal of the first field that fails."""
    updates: Updates = {}
    for step in (_core, _scripts, _context, _run_fields):
        if refused := step(c, job, updates):
            return refused
    return updates


def _normalize(c: Call, raw: dict[str, Any], u: Updates) -> None:
    """Re-derive `repeat` when the schedule kind flips, normalize each field, and turn `pinned`
    into the model pin it stands for."""
    old, new = _store.schedule_kind(raw), (u.get("schedule") or {}).get("kind")
    if "schedule" in u and "repeat" not in u and old != new:
        rep = dict(_store.repeat(raw))
        if new == "once" and rep.get("times") is None:
            u["repeat"] = {**rep, "times": 1, "completed": rep.get("completed", 0)}
        elif new != "once" and old == "once" and rep.get("times") == 1:
            u["repeat"] = {**rep, "times": None, "completed": rep.get("completed", 0)}
    checks: dict[str, Callable[[Any], Any]] = {
        "enabled_toolsets": _checks.toolsets,
        "workdir": lambda v: None if v in (None, "", False) else _checks.workdir(v, c.ctx.environ),
        "monitor_script": _text, "monitor_url": _text, "timezone": _checks.timezone,
        "grace_minutes": _checks.grace_minutes,
        "catch_up": lambda v: _checks.tristate(v, "catch_up", "use the default"),
        "wrap_response": lambda v: _checks.tristate(v, "wrap_response", "inherit cron.wrap_response")}
    for key, check in checks.items():
        if key in u:
            u[key] = check(u[key])
    if isinstance(u.get("repeat"), dict):
        done = _store.repeat(raw).get("completed", 0)
        u["repeat"] = {**u["repeat"], "times": _checks.repeat_times(u["repeat"].get("times"))}
        u["repeat"].setdefault("completed", done)
    if "pinned" in u and "model" not in u:
        if not u.pop("pinned"):
            u["provider"], u["model"] = None, None
        elif not _text(raw.get("model")):  # an existing pin stays as it is
            u["provider"], u["model"] = c.main_pin()


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def merger(c: Call, job_id: str) -> Callable[[dict[str, Any], Updates], dict[str, Any]]:
    def merge(raw: dict[str, Any], u: Updates) -> dict[str, Any]:
        _normalize(c, raw, u)
        merged = align_skills({**raw, **u})
        guard_terminal(raw, merged, job_id)
        if _MODE_KEYS & u.keys():
            _checks.mode(merged.get("monitor_script") or None, merged.get("monitor_url") or None,
                         bool(merged.get("no_agent")), _text(merged.get("script")))
        if _PAYLOAD_KEYS & u.keys() and _empty(merged):
            raise ValueError(EMPTY_PAYLOAD)
        if {"timezone", "grace_minutes"} & u.keys():
            _checks.schedule_knobs(_store.schedule_kind(merged), merged.get("timezone"), merged.get("grace_minutes"))
            if "timezone" in merged and not merged["timezone"]:
                del merged["timezone"]  # an absent key is how the file says "inherit"
            if "grace_minutes" in merged and merged["grace_minutes"] is None:
                del merged["grace_minutes"]
        _reschedule(c, merged, u)
        return merged
    return merge


def _empty(record: dict[str, Any]) -> bool:
    if _store.text(record.get("prompt")).strip() or _store.text(record.get("script")).strip():
        return False
    return not _store.skills(record.get("skill"), record.get("skills"))


def _reschedule(c: Call, merged: dict[str, Any], u: Updates) -> None:
    """A new schedule, or a new zone for the same one, moves the next run (unless paused)."""
    schedule = Schedule.from_json(merged.get("schedule"))
    zone = c.job_zone(merged.get("timezone"))
    if "schedule" in u:
        merged["schedule_display"] = u.get("schedule_display", merged.get("schedule_display"))
        if merged.get("state") != "paused" and schedule is not None:
            nxt = _schedule.next_run(schedule, zone, c.now())
            if nxt is None and schedule.kind == "once":
                raise ValueError(f"Requested one-shot time {schedule.run_at} is more than "
                                 f"{_schedule.ONESHOT_GRACE_SECONDS}s in the past and cannot be scheduled.")
            merged["next_run_at"] = nxt
        merged.pop("quota_hold_until", None)
        merged.pop("quota_hold_cron_expr", None)
    elif "timezone" in u and merged.get("state") != "paused" and schedule is not None and \
            (nxt := _schedule.next_run(schedule, zone, c.now())) is not None:
        merged["next_run_at"] = nxt  # the stored instant was computed in the old zone
