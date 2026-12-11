"""A finished cron run's own session filed into its profile's Inbox (`deliver: inbox`), as `main`'s
`cron/inbox.py` files it: nothing is copied; the run's conversation gets the `cron_inbox` marker (job
id, job name, when, a preview of the result) and is unread until someone opens it. Filing twice
changes nothing, so a repeated delivery of one run files it once.
"""
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.store.db import Database

PREVIEW_CHARS = 280
NO_SESSION = "inbox: this run has no session to file"


def file_run(db: Database, session: str | None, job_id: str, job_name: str, output: str, now: float) -> str | None:
    """File run session *session* into the Inbox; None once filed, else why not."""
    from hermes.core.ids import InvalidId, session_id
    from hermes.store.session_rows import file_in_inbox

    if not session:
        return NO_SESSION
    try:
        sid = session_id(session)
    except InvalidId:
        return f"{NO_SESSION} (not a session id)"
    preview = " ".join(output.split())[:PREVIEW_CHARS]
    marker: dict[str, str | float | int | bool | None] = {"job_id": job_id, "job_name": job_name or job_id,
                                                         "delivered_at": now, "preview": preview}
    return None if file_in_inbox(db, sid, dict(marker)) is not None else f"{NO_SESSION} (it was deleted)"
