"""A finished cron run's own session filed into its profile's Inbox (`deliver: inbox`), as `main`'s
`cron/inbox.py` files it: nothing is copied; the run's conversation gets the `cron_inbox` marker (job
id, job name, when, a preview of the result) and is unread until someone opens it. Filing twice
changes nothing, so a repeated delivery of one run files it once.
"""
from typing import TYPE_CHECKING

from hermes.core import ids

if TYPE_CHECKING:
    from hermes.cron.deliver import Report
    from hermes.rpc.host import App
    from hermes.store.db import Database

PREVIEW_CHARS = 280
NO_SESSION = "inbox: this run has no session to file"


def file_run(db: Database, session: str | None, job_id: str, job_name: str, output: str, now: float) -> str | None:
    """File run session *session* into the Inbox; None once filed, else why not."""
    from hermes.store.session_rows import file_in_inbox

    try:
        ident = ids.session_id(session)
    except ids.InvalidId:  # none recorded, or text no session could be named by
        return NO_SESSION
    preview = " ".join(output.split())[:PREVIEW_CHARS]
    marker: dict[str, str | float | int | bool | None] = {"job_id": job_id, "job_name": job_name or job_id,
                                                         "delivered_at": now, "preview": preview}
    return None if file_in_inbox(db, ident, dict(marker)) is not None else f"{NO_SESSION} (it was deleted)"


class NoRoute(ValueError):
    """The origin chat of a result is gone (or is a routine's own run): nothing can file the note there."""


def deliver_note(app: App, session: str, report: Report) -> None:
    """An origin chat receives the result in its FIFO, including a failure before admission."""
    from hermes.gateway.bots.botchat import delivery_id
    from hermes.rpc.handlers.records import session_ref
    from hermes.rpc.types import RequestId

    row = app.services.catalog.get(session)
    if row is None or row.source == "cron" or not report.execution:
        raise NoRoute("the creating conversation or execution is unavailable")
    request = delivery_id(report.job_id, report.execution, row.id)
    app.services.live.note(session_ref(row.id), RequestId(f"local:{request}"), report.output,
                           diagnostic=report.failure)
