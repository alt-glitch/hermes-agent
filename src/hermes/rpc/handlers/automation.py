"""Scheduled jobs and the messaging gateway.

Read cron/jobs.json and gateway state under the active profile. All job changes use
`cronjob_manage`, including runs handed off to the gateway scheduler for this home.
"""

import datetime as dt
from collections.abc import Mapping
from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Literal

from hermes.core import ids
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home, ProfileId
from hermes.core.json import JsonMapping, JsonObject, JsonValue, parse_object
from hermes.plugins import automation_blueprints
from hermes.rpc import cron_types as ct
from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files, cron_runs, profiles
from hermes.rpc.handlers.gateway_state import read as read_gateway
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import CronJob, CronJobId, ModelChoice, PlatformStatus
from hermes.store import inbox
from hermes.tools.registry.types import ConversationState, ToolContext
from hermes.tools.scheduling import jobs, removal

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services
    from hermes.tools.scheduling.tool.manage import OperatorOptions

_PLATFORM_STATES: Mapping[str, Literal["connected", "connecting", "disconnected", "error", "disabled"]] = {
    "connected": "connected", "connecting": "connecting", "retrying": "connecting", "disconnected": "disconnected",
    "paused": "disconnected", "fatal": "error", "disabled": "disabled"}


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.CRON_LIST)(cron_list)
    handlers.add(m.CRON_PROFILE)(cron_profile)
    handlers.add(m.CRON_TARGETS)(cron_targets)
    handlers.add(m.CRON_BLUEPRINTS)(cron_blueprints)
    handlers.add(m.CRON_INSTANTIATE)(cron_instantiate)
    handlers.add(m.CRON_SAVE)(cron_save)
    handlers.add(m.CRON_DELETE)(cron_delete)
    handlers.add(m.CRON_REMOVAL)(cron_removal)
    handlers.add(m.CRON_RUN)(cron_run)
    handlers.add(m.CRON_HISTORY)(cron_runs.history)
    handlers.add(m.CRON_CANCEL)(cron_runs.cancel)
    handlers.add(m.INBOX_LIST)(inbox_list)
    handlers.add(m.INBOX_READ)(inbox_read)
    handlers.add(m.GATEWAY_STATUS)(gateway_status)


# Cron.


def inbox_list(call: Call[Services], params: m.ListInbox) -> m.InboxPage:
    if not 1 <= params.limit <= inbox.WINDOW:
        raise Fail("invalid_params", f"limit must be between 1 and {inbox.WINDOW}", path="$.limit")
    results = inbox.recent(call.services.state)
    items = tuple(m.InboxItem(session=session_ref(item.session), job_id=CronJobId(item.job_id),
                              job_name=item.job_name, delivered_at=item.delivered_at, preview=item.preview,
                              unread=item.unread, running=item.running) for item in results[:params.limit])
    return m.InboxPage(items=items, unread_count=sum(item.unread for item in results))


def inbox_read(call: Call[Services], params: m.ReadInbox) -> m.InboxReceipt:
    try:
        session = ids.stored_session_id(params.session)
    except ids.InvalidId as error:
        raise Fail("invalid_params", str(error), path="$.session") from None
    root = inbox.mark(call.services.state, session, params.read)
    if root is None:
        raise Fail("not_found", "This scheduled result is no longer in the Inbox.")
    call.services.streams.emit(None, ev.SessionsChanged(session=session_ref(root), change="updated"))
    return m.InboxReceipt(session=session_ref(root), unread=not params.read)


def cron_blueprints(call: Call[Services], params: m.Empty) -> ct.CronBlueprints:
    from hermes.tools.scheduling.blueprints import catalog

    items = []
    for row in catalog.available(automation_blueprints(call.services.home, config_files.environ())).values():
        prefill = None
        try:
            job = catalog.fill(row, {})
        except ValueError:
            pass  # This form needs at least one answer before there is a draft job.
        else:
            prefill = ct.BlueprintDraft(prompt=job.prompt, schedule=job.schedule, deliver=job.deliver,
                                        skills=job.skills)
        items.append(ct.AutomationBlueprint(
            key=row.key, title=row.title, description=row.description, category=row.category,
            tags=row.tags, plugin=row.key.rpartition(":")[0] or None, prefill=prefill,
            fields=tuple(ct.BlueprintField(**asdict(slot)) for slot in row.slots)))
    return ct.CronBlueprints(blueprints=tuple(items))


def cron_instantiate(call: Call[Services], params: ct.ScheduleBlueprint) -> CronJob:
    from hermes.tools.scheduling.blueprints import catalog

    template = catalog.available(automation_blueprints(call.services.home, config_files.environ())).get(params.key)
    if template is None:
        raise Fail("not_found", f"No such blueprint: {params.key}", path="$.key")
    try:
        job = catalog.fill(template, params.values)
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.values") from None
    return cron_save(call, m.SaveCronJob(id=None, name=job.name, prompt=job.prompt, schedule=job.schedule,
                                        deliver=job.deliver, skills=job.skills or None))


def cron_targets(call: Call[Services], params: m.Empty) -> ct.CronTargets:
    """Offer profile-local destinations and the same home channels the gateway will send to."""
    targets = [ct.CronTarget(id="local", name="Local", home_target_set=True),
               ct.CronTarget(id="inbox", name="Inbox", home_target_set=True)]
    if call.services.messaging is not None:
        targets.extend(call.services.messaging.cron_targets())
    try:
        profiles = [ProfileId.DEFAULT, *call.services.home.store.profiles()]
    except PermissionError:
        profiles = [call.services.home.profile]
    targets.extend(ct.CronTarget(id=f"bot-chat:{profile.name}", name=f"Bot Chat ({profile.name})",
                                 home_target_set=True) for profile in profiles)
    return ct.CronTargets(targets=tuple(targets))


def cron_list(call: Call[Services], params: m.Empty) -> m.CronJobs:
    return _snapshot(call.services.home, cron_runs.live(call.services))


def cron_profile(call: Call[Services], params: m.ProfileRef) -> m.CronJobs:
    home = profiles.live_profile(call.services.home.store, params.name)
    return _snapshot(home, cron_runs.profile_live(home))


def _snapshot(home: Home, live: tuple[ct.CronAttempt, ...]) -> m.CronJobs:
    records = cron_runs.jobs(home)
    return m.CronJobs(jobs=tuple(_job(job) for job in records), live=live,
                      options=tuple(_options(job) for job in records))


def _options(job: JsonMapping) -> ct.CronOptions:
    model = str(job.get("model") or "")
    choice = ModelChoice(provider=str(job.get("provider") or ""), model=model) if model else None
    catch = job.get("catch_up")
    silent = job.get("last_run_silent")
    times = jobs.repeat(job).get("times")
    refs = job.get("context_from")
    links = refs if isinstance(refs, list) else [refs]
    delivery_error = job.get("last_status") == "delivery_failed" or bool(job.get("last_delivery_error"))
    return ct.CronOptions(id=CronJobId(str(job["id"])), model=choice,
                          catch_up=catch if isinstance(catch, bool) else None,
                          script=str(job.get("script") or "") or None, script_only=job.get("no_agent") is True,
                          last_error=str(job.get("last_error") or "") or None,
                          run_limit=times if type(times) is int and times > 0 else None,
                          queued_at=_instant(job.get("manual_run_at")),
                          last_run_silent=silent if isinstance(silent, bool) else None,
                          remember=any(isinstance(ref, str) and ref.lower() == "self" for ref in links),
                          spent=jobs.terminal(job) and not jobs.recoverable_error(job),
                          delivery_error=delivery_error, revision=jobs.revision(job),
                          cancelled=job.get("last_status") == "cancelled", completed=job.get("state") == "completed")


def cron_save(call: Call[Services], params: m.SaveCronJob) -> CronJob:
    from hermes.tools.scheduling.tool.manage import ModelEdit, OperatorOptions

    if params.run_limit is not None and params.run_limit < 0:
        raise Fail("invalid_params", "Run limit must be zero or a positive integer.", path="$.run_limit")
    editor = OperatorOptions(ModelEdit((params.model.provider, params.model.model) if params.model else None,
                                       params.reset_model), params.catch_up)
    if params.id is None:
        if params.revision is not None:
            raise Fail("invalid_params", "Creating a job does not take a revision.", path="$.revision")
        made = _manage(call, action="create", editor=editor, name=params.name, schedule=params.schedule,
                       prompt=params.prompt, deliver=params.deliver, paused=not params.enabled,
                       skills=list(params.skills) if params.skills else None,
                       repeat=params.run_limit, continuity=params.remember)
        return _job(_stored(call, CronJobId(str(made["job_id"]))))
    raw = _stored(call, params.id, params.revision)
    expected = jobs.revision(raw)
    shown = _job(raw)
    changes: JsonObject = {key: value for key, value in (
        ("name", params.name), ("prompt", params.prompt), ("deliver", params.deliver))
        if getattr(shown, key) != value}
    if params.run_limit is not None:
        changes["repeat"] = params.run_limit
    if params.remember is not None:
        changes["continuity"] = params.remember
    if params.schedule.strip() != shown.schedule:
        changes["schedule"] = params.schedule
    if changes or editor != OperatorOptions():
        if params.enabled != shown.enabled:
            editor = replace(editor, enabled=params.enabled)
        _manage(call, action="update", editor=editor, expected=expected, job_id=params.id, **changes)
    elif params.enabled != shown.enabled:
        _manage(call, action="resume" if params.enabled else "pause", expected=expected, job_id=params.id)
    return _job(_stored(call, params.id))


def cron_removal(call: Call[Services], params: ct.CronRemoval) -> ct.CronRemovalState:
    store = jobs.Store(call.services.home, lambda: dt.datetime.now(dt.UTC))
    try:
        key = ids.job_id(params.id)
        status, remaining = removal.change(store, key, params.action, params.revision, params.token)
    except ids.InvalidId as error:
        raise Fail("invalid_params", str(error), path="$.id") from None
    except (jobs.StoreError, ValueError, OSError) as error:
        raise Fail("conflict", str(error)) from None
    return ct.CronRemovalState(status=status, remaining_ms=remaining)


def cron_delete(call: Call[Services], params: m.CronJobRef) -> m.Deleted:
    try:
        raw = _stored(call, params.id, params.revision)
    except Fail as missing:
        if missing.kind == "not_found":
            return m.Deleted(deleted=False)
        raise
    _manage(call, action="remove", job_id=params.id, expected=jobs.revision(raw))
    return m.Deleted(deleted=True)


def cron_run(call: Call[Services], params: m.RunCronJob) -> m.CronRun:
    from hermes.tools.scheduling.tool.manage import OperatorOptions

    raw = _stored(call, params.id, params.revision)
    answer = _manage(call, action="run", job_id=params.id, expected=jobs.revision(raw),
                     editor=OperatorOptions(resume=params.resume))
    job = answer.get("job")
    if isinstance(job, dict) and job.get("executed") is False and job.get("execution_skipped"):
        raise Fail("conflict", str(job["execution_skipped"]))
    return m.CronRun(session=None)  # queued: the scheduler starts the run within a tick, in a fresh session


def _stored(call: Call[Services], job_id: CronJobId, expected: str | None = None) -> JsonMapping:
    """The exact record behind cron.list, before any defaults are filled in."""
    try:
        store = jobs.Store(call.services.home, lambda: dt.datetime.now(dt.UTC))
        record = store.read().find(job_id, expected=expected)
    except jobs.ChangedJob as error:
        raise Fail("conflict", str(error)) from None
    except jobs.StoreError as error:
        raise Fail("internal", str(error)) from None
    if record is None:
        raise Fail("not_found", f"no scheduled job {job_id!r}", path="$.id")
    return record


def _manage(call: Call[Services], *, editor: OperatorOptions | None = None, expected: str | None = None,
            **args: JsonValue) -> JsonObject:
    """One `cronjob_manage` action as `hermes cron` runs it (`hermes.cli.commands.cron._api`); its
    refusal becomes the wire's error (no scheduler: `unsupported`)."""
    from hermes.tools.scheduling.tool.manage import NO_SCHEDULER, cronjob_manage

    home, environ = call.services.home, config_files.environ()
    config = ConfigStore(home.path).load(lookup=environ.get)
    tool = ToolContext(home=home, cwd=home.path, environ=environ, config=config, session_id="rpc",
                       platform=call.connection.client or "rpc", state=ConversationState(), async_delivery=False)
    try:
        action = {k: v for k, v in args.items() if v is not None}
        answer = parse_object(cronjob_manage(action, tool, editor=editor, expected=expected))
    except jobs.ChangedJob as error:
        raise Fail("conflict", str(error)) from None
    if answer.get("success") is False or (answer.get("error") and "job" not in answer):
        message = str(answer.get("error") or "the job could not be changed")
        raise Fail("unsupported" if message == NO_SCHEDULER else "not_found" if "not found" in message
                   else "invalid_params", message)
    return answer


def _job(job: JsonMapping) -> CronJob:
    schedule = job.get("schedule")
    shown = job.get("schedule_display") or (schedule.get("display") or schedule.get("expr")
                                            if isinstance(schedule, dict) else schedule)
    status = job.get("last_status")
    deliver = job.get("deliver")
    return CronJob(
        id=CronJobId(str(job["id"])), name=str(job.get("name") or job["id"]), schedule=str(shown or ""),
        prompt=str(job.get("prompt") or ""), enabled=jobs.runnable(job),
        next_run_at=_instant(job.get("next_run_at")), last_run_at=_instant(job.get("last_run_at")),
        last_status=None if status in (None, "cancelled") else "running" if status == "running"
        else "ok" if status == "ok" else "error",
        deliver=",".join(map(str, deliver)) if isinstance(deliver, list) else str(deliver or "local"))


def _instant(value: JsonValue) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return dt.datetime.fromisoformat(value.strip()).timestamp()
    except ValueError:
        return None


# Gateway.


def gateway_status(call: Call[Services], params: m.Empty) -> m.GatewayStatus:
    facts = read_gateway(call.services.home.path)
    platforms = facts.state.get("platforms")
    running = facts.pid is not None
    rows = []
    for name, entry in sorted(platforms.items() if isinstance(platforms, dict) else ()):
        if ":" in str(name) or not isinstance(entry, dict):
            continue  # a multiplexed profile's platform: that profile's own status shows it
        state = _PLATFORM_STATES.get(str(entry.get("state")), "disconnected")
        state = state if running or state == "disabled" else "disconnected"
        rows.append(PlatformStatus(name=str(name), state=state, detail=str(entry.get("error_message") or "")))
    return m.GatewayStatus(running=running, pid=facts.pid, platforms=tuple(rows))
