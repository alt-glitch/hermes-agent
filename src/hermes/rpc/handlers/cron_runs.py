"""Per-profile execution history, including pre-ledger runs, and attempt-specific Stop."""

from contextlib import closing
from typing import TYPE_CHECKING

from hermes.rpc import cron_types as ct
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.server import Call, Fail
from hermes.rpc.types import CronJobId
from hermes.store import admissions

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services
    from hermes.store.cron import Execution


def _attempt(services: Services, row: Execution, session: str | None) -> ct.CronAttempt:
    from hermes.cron import cancellation
    from hermes.store.cron import OPEN

    stopping = row.status in OPEN and cancellation.reason(services.home.path / "cron", row.id) is not None
    return ct.CronAttempt(id=CronJobId(row.job_id), execution=row.id, status=row.status.value,
                          session=session_ref(session) if session else None,
                          started_at=(row.started_at or row.claimed_at).epoch,
                          finished_at=row.finished_at.epoch if row.finished_at else None,
                          error=row.error, delivery=row.delivery, stopping=stopping)


def live(services: Services) -> tuple[ct.CronAttempt, ...]:
    from hermes.core import proc
    from hermes.cron.scheduler import host_liveness
    from hermes.store.cron import open_executions

    if not (services.home.path / "cron" / "executions.db").exists():
        return ()
    with closing(open_executions(services.home.path)) as ledger:
        rows = ledger.open_rows()
    return tuple(_attempt(services, row, admissions.run_session(services.state, row.job_id, row.id))
                 for row in rows if host_liveness(row.owner) is not proc.Verdict.OTHER)


def history(call: Call[Services], params: ct.CronRuns) -> ct.CronHistory:
    from hermes.core.ids import JobId
    from hermes.store.cron import open_executions

    if not 1 <= params.limit <= 100:
        raise Fail("invalid_params", "limit must be between 1 and 100", path="$.limit")
    if not params.id:
        raise Fail("invalid_params", "A job id is required.", path="$.id")
    services = call.services
    rows = []
    if (services.home.path / "cron" / "executions.db").exists():
        with closing(open_executions(services.home.path)) as ledger:
            rows = ledger.history(JobId(params.id), params.limit)
    chats = admissions.recent_runs(services.state, params.id, params.limit)
    sessions = {chat.execution: chat.id for chat in chats}
    runs = [_attempt(services, row, sessions.get(row.id)) for row in rows]
    matched = {row.id for row in rows}
    for chat in chats:
        if chat.execution not in matched:
            runs.append(ct.CronAttempt(id=params.id, session=session_ref(chat.id), execution=chat.execution,
                                       started_at=chat.started, finished_at=chat.ended,
                                       status="completed" if chat.ended is not None else "unknown",
                                       error=None, delivery=None, stopping=False))
    runs.sort(key=lambda row: row.started_at, reverse=True)
    return ct.CronHistory(runs=tuple(runs[:params.limit]))


def cancel(call: Call[Services], params: ct.CancelCron) -> ct.CronCancellation:
    """A late Stop can never land on a different run of the same job."""
    from hermes.cron import cancellation
    from hermes.store.cron import OPEN, open_executions

    home = call.services.home.path
    if not (home / "cron" / "executions.db").exists():
        raise Fail("not_found", "No execution ledger for this profile.")
    with closing(open_executions(home)) as ledger:
        row = ledger.get(params.execution)
        if row is None or row.job_id != params.id:
            raise Fail("not_found", "No such execution for this job.")
        requested = row.status in OPEN
        if requested:
            cancellation.request_cancel(home / "cron", row.id, "Stopped from the Desktop")
            latest = ledger.get(row.id)
            if latest is None or latest.status not in OPEN:
                cancellation.clear(home / "cron", row.id)
                requested = latest is not None and latest.status == "cancelled"
    return ct.CronCancellation(execution=params.execution, requested=requested)
