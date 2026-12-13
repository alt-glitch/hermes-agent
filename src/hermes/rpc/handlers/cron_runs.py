"""Per-profile execution history, including pre-ledger runs, and attempt-specific Stop."""

from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING

from hermes.core import clock, fs, ids, proc
from hermes.core.home import Home
from hermes.core.json import JsonObject
from hermes.rpc import cron_types as ct
from hermes.rpc.handlers import config_files
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.server import Call, Fail
from hermes.rpc.types import CronJobId
from hermes.store import admissions
from hermes.store.cron import OPEN, Execution, open_executions, read_open_executions
from hermes.tools.scheduling import cancellation
from hermes.tools.scheduling.runs import host_liveness, job_zone, recent_documents

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def jobs(home: Home) -> list[JsonObject]:
    raw = fs.read_json(home.path / "cron" / "jobs.json")
    if isinstance(raw, fs.Corrupt):
        raise Fail("internal", f"cron/jobs.json cannot be read: {raw.reason}")
    jobs = raw.get("jobs") if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    if isinstance(jobs, dict):  # an id-keyed map some tools write
        jobs = [{"id": key, **value} for key, value in jobs.items() if isinstance(value, dict)]
    return [job for job in (jobs or ()) if isinstance(job, dict) and job.get("id")]


def _attempt(home: Home, row: Execution, session: str | None) -> ct.CronAttempt:
    stopping = row.status in OPEN and cancellation.reason(home.path / "cron", row) is not None
    return ct.CronAttempt(id=CronJobId(row.job_id), execution=row.id, status=row.status.value,
                          session=session_ref(session) if session else None,
                          started_at=(row.started_at or row.claimed_at).epoch,
                          finished_at=row.finished_at.epoch if row.finished_at else None,
                          error=row.error, delivery=row.delivery, stopping=stopping)


def profile_live(home: Home) -> tuple[ct.CronAttempt, ...]:
    # Opening an attempt's chat belongs to the owner and goes through cron.history.
    return tuple(_attempt(home, row, None) for row in read_open_executions(home.path)
                 if host_liveness(row.owner) is not proc.Verdict.OTHER)


def live(services: Services) -> tuple[ct.CronAttempt, ...]:
    if not (services.home.path / "cron" / "executions.db").exists():
        return ()
    with closing(open_executions(services.home.path)) as ledger:
        rows = ledger.open_rows()
    return tuple(_attempt(services.home, row, admissions.run_session(services.state, row.job_id, row.id))
                 for row in rows if host_liveness(row.owner) is not proc.Verdict.OTHER)


def history(call: Call[Services], params: ct.CronRuns) -> ct.CronHistory:
    if not 1 <= params.limit <= 100:
        raise Fail("invalid_params", "limit must be between 1 and 100", path="$.limit")
    try:
        key = ids.job_id(params.id)
    except ids.InvalidId as error:
        raise Fail("invalid_params", str(error), path="$.id") from None
    services = call.services
    rows = []
    if (services.home.path / "cron" / "executions.db").exists():
        with closing(open_executions(services.home.path)) as ledger:
            rows = ledger.history(key, params.limit)
    chats = admissions.recent_runs(services.state, params.id, params.limit)
    sessions = {chat.execution: chat for chat in chats if isinstance(chat, admissions.RunSession)}
    runs = []
    for row in rows:
        chat = sessions.get(row.id)
        run = _attempt(services.home, row, chat.id if chat else None)
        runs.append(replace(run, preview=chat.title) if chat else run)
    matched = {row.id for row in rows}
    for chat in chats:
        execution = chat.execution if isinstance(chat, admissions.RunSession) else None
        if execution not in matched:
            # Older sessions have no execution id. Match one unclaimed ledger
            # entry by the time it ran, never by a reused job id alone.
            if execution is None:
                index = _writer(runs, chat.started, allow_session=False)
                if index is not None:
                    runs[index] = replace(runs[index], session=session_ref(chat.id), preview=chat.title)
                    continue
            runs.append(ct.CronAttempt(id=params.id, session=session_ref(chat.id), execution=execution,
                                       preview=chat.title,
                                       started_at=chat.started, finished_at=chat.ended,
                                       status="completed" if chat.ended is not None else "unknown",
                                       error=None, delivery=None, stopping=False))
    _outputs(services, key, runs, params.limit)
    runs.sort(key=lambda row: row.started_at, reverse=True)
    return ct.CronHistory(runs=tuple(runs[:params.limit]))


def _writer(runs: list[ct.CronAttempt], at: float, *, allow_session: bool, used: set[int] | None = None) -> int | None:
    """A run's file may be stamped at either end of its lifetime, rounded down to seconds."""
    choices = [i for i, run in enumerate(runs) if (allow_session or run.session is None)
               and (not used or i not in used) and run.status != "missed"
               and run.started_at - 1 <= at <= (run.finished_at or run.started_at) + 1]
    return min(choices, key=lambda i: min(abs(runs[i].started_at - at),
                                         abs((runs[i].finished_at or runs[i].started_at) - at)), default=None)


def _outputs(services: Services, key: ids.JobId, runs: list[ct.CronAttempt], limit: int) -> None:
    """Script jobs have no session. A job may change between agent and script mode."""
    home = services.home
    folder = home.path / "cron" / "output" / key
    job = next((entry for entry in jobs(services.home) if entry.get("id") == key), {})
    if not folder.is_dir() and (runs or not job.get("last_run_at")):
        return
    environ = config_files.environ(home)
    named = environ.get("HERMES_TIMEZONE") or config_files.read(home).user.get("timezone")
    zone = job_zone(job, clock.zone_or_host(named if isinstance(named, str) else None, environ=environ)[0])
    if folder.is_dir():
        used: set[int] = set()
        for at, preview in recent_documents(folder, zone, limit):
            match = _writer(runs, at, allow_session=True, used=used)
            if match is not None:
                used.add(match)
                if runs[match].session is None:
                    runs[match] = replace(runs[match], preview=preview)
                continue
            runs.append(ct.CronAttempt(id=CronJobId(key), session=None, execution=None, started_at=at,
                                       finished_at=at, status="unknown", error=None, delivery=None, stopping=False,
                                       preview=preview))
            used.add(len(runs) - 1)
    if not runs and job.get("last_run_at"):
        try:
            last = clock.parse_instant(job["last_run_at"], zone).epoch
        except ValueError:
            return
        status = job.get("last_status")
        runs.append(ct.CronAttempt(id=CronJobId(key), session=None, execution=None, started_at=last,
                                   finished_at=last, status="cancelled" if status == "cancelled" else
                                   "completed" if status == "ok" else "failed" if status == "error" else "unknown",
                                   error=str(job.get("last_error") or "") or None,
                                   delivery=None, stopping=False))


def cancel(call: Call[Services], params: ct.CancelCron) -> ct.CronCancellation:
    """A late Stop can never land on a different run of the same job."""
    home = call.services.home.path
    if not (home / "cron" / "executions.db").exists():
        raise Fail("not_found", "No execution ledger for this profile.")
    with closing(open_executions(home)) as ledger:
        row = ledger.get(params.execution)
        if row is None or row.job_id != params.id:
            raise Fail("not_found", "No such execution for this job.")
        requested = row.status in OPEN
        if requested:
            cancellation.request_cancel(home / "cron", row, "Stopped from the Desktop")
            latest = ledger.get(row.id)
            if latest is None or latest.status not in OPEN:
                cancellation.clear(home / "cron", row)
                requested = latest is not None and latest.status == "cancelled"
    return ct.CronCancellation(execution=params.execution, requested=requested)
