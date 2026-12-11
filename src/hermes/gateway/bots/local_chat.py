"""A routine's result filed into a desktop or terminal chat (`origin` platform `local`): a note, never a turn.

A job created from the desktop or the terminal UI remembers the chat it was made in (`{"platform": "local",
"chat_id": <session id>}`); delivered to `origin`, `main` writes the result into that chat's history as a note the
next turn sees, without a model call (`gateway/session_cron.py` `deliver_to_local_chat`, 65cac9a4c8; #143547:
"a turn over it would only spend a model call"). Here: one `user` row labelled `internal_notification` (`main`'s
display kind for words from outside), written while the session is idle in every process (`Live.exclusive`), so it
never lands between the rows of a running turn: a busy session is waited on, as `main`'s queue held the note behind
the turn, up to `WAIT`. A delivery is written once: its row's uid is a function of the run and the session, so a
retried or repeated delivery finds it there. A failed run's notice is marked `notification_category: diagnostic`
in the row's display metadata, as `main` marks it.
"""

import asyncio
import hashlib
import json
import time
from typing import TYPE_CHECKING, Final

from hermes.core import ids
from hermes.core.units import Seconds, seconds
from hermes.cron.deliver import Report, Sent, Target
from hermes.rpc import events as ev
from hermes.rpc.host import Busy, BusyElsewhere, message_of
from hermes.store.records import MessageRecord
from hermes.store.sessions import SessionStore

if TYPE_CHECKING:
    from hermes.rpc.host import App

LOCAL: Final = "local"
WAIT: Final = seconds(60.0)
"""How long a note waits for a running turn to end (`main`'s owner answered within 60 s or the delivery was not
confirmed)."""
RETRY: Final = seconds(0.25)
NOTE_KIND: Final = "internal_notification"


def note_uid(report: Report, session: str) -> str:
    """The row id of delivering *report*'s run into *session*: the same run and chat always name the same row."""
    identity = json.dumps([report.job_id, report.execution or "", session], ensure_ascii=False)
    return "cron-" + hashlib.sha256(identity.encode()).hexdigest()[:32]


async def deliver(app: App, target: Target, text: str, report: Report, *, wait: Seconds = WAIT) -> Sent:
    """File *text* into the local chat *target* names; `Sent(False, <main's words>)` when it cannot."""
    where = f"local chat {target.chat_id}"
    try:
        session = ids.stored_session_id(target.chat_id)
    except ids.InvalidId:
        return Sent(False, f"{where}: delivery refused: the chat has no committed route")
    services = app.services
    if services.catalog.get(session) is None:
        return Sent(False, f"{where}: delivery refused: the chat has no committed route")
    record = MessageRecord(role="user", content=text, timestamp=time.time(), uid=note_uid(report, session),
                           display_kind=NOTE_KIND,
                           display_metadata={"notification_category": "diagnostic"} if report.failure else None)
    store = SessionStore(services.state)

    def write() -> tuple[None, ev.Event | None]:
        rowid = store.append_once(session, record)
        stored = services.catalog.message(rowid) if rowid is not None else None
        return None, (ev.MessageCommitted(message=message_of(stored)) if stored is not None else None)

    deadline = time.monotonic() + wait
    while True:
        try:
            await asyncio.to_thread(services.live.exclusive, session, write)
            return Sent(True)
        except (Busy, BusyElsewhere) as busy:
            if time.monotonic() >= deadline:
                return Sent(False, f"{where}: delivery not confirmed: {busy!r}")
        await asyncio.sleep(RETRY)
