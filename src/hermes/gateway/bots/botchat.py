"""A profile's canonical Bot Chat: the conversation titled `Bot Chat`, found by its title, created when
missing as `main`'s delivery door created it, and a message admitted into it once per `DeliveryId`.

The Bot Chat's identity is its title (`main`'s contract: the desktop's Agents view, `message_agent`
and cron all address it so); the session id behind the title is looked up at each delivery, so a
retired Bot Chat makes the next delivery create a new one. The title is unique in `state.db`, which
is what makes creation safe against a desktop or a second delivery creating it at the same moment:
the loser of the insert reads the winner's row.

A message is admitted through the profile's rpc registry (`turn.send` with `notice`), under a
request id that is a pure function of what is delivered (`delivery_id`). The registry stores that id
before the turn runs and answers a second send of it as a duplicate, so a retried delivery, or one
repeated after a restart, never puts the message in twice.
"""
import contextlib
import hashlib
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, NewType

if TYPE_CHECKING:
    from hermes.rpc.host import App
    from hermes.store.db import Database

DeliveryId = NewType("DeliveryId", str)
"""One delivery into a Bot Chat: the rpc request id its message is admitted under (`bot:<sha256>`)."""

SOURCE = "cli"
"""`main` minted a missing Bot Chat as `hermes chat --in ~ -c "Bot Chat" --create-if-missing` did."""


def delivery_id(job: str, execution: str, target: str) -> DeliveryId:
    """The id of delivering execution *execution* of job *job* into profile *target*'s Bot Chat: the
    same three always name the same delivery, whichever process or attempt makes it."""
    if not job or not execution or not target:
        raise ValueError("a delivery id needs the job, its execution and the target profile")
    digest = hashlib.sha256(json.dumps([job, execution, target], ensure_ascii=False).encode()).hexdigest()
    return DeliveryId(f"bot:{digest}")


def cron_message(job_name: str, output: str) -> str:
    """The user turn a routine's result becomes in a Bot Chat (`main`'s `bot_chat_message`)."""
    return (f'[Cronjob "{job_name}" output — scheduled job, not the user. Review it, act on anything that '
            f"needs action, and summarize for the chat.]\n\n{output}")


@dataclass(frozen=True, slots=True)
class Admitted:
    session: str
    duplicate: bool   # this delivery was admitted before: nothing new was put in


def find(db: Database) -> str | None:
    """The id of the session holding the Bot Chat title, or None when the profile has none."""
    from hermes.store.sessions import BOT_CHAT_TITLE

    row = db.read(lambda conn: conn.execute("SELECT id FROM sessions WHERE title = ?", (BOT_CHAT_TITLE,)).fetchone())
    return str(row[0]) if row is not None else None


def ensure(db: Database) -> str:
    """The Bot Chat's session id, its empty row created first when the profile has none."""
    from hermes.core.ids import new_local_session_id
    from hermes.core.units import epoch_seconds
    from hermes.store.catalog import TitleTaken
    from hermes.store.session_rows import Reservation, reserve
    from hermes.store.sessions import BOT_CHAT_TITLE

    found = find(db)
    if found is not None:
        return found
    with contextlib.suppress(TitleTaken):   # created meanwhile (a desktop, another delivery): that row is it
        reserve(db, Reservation(id=new_local_session_id(), source=SOURCE, title=BOT_CHAT_TITLE, system_prompt=None,
                                model=None, lock=None, at=epoch_seconds(time.time())))
    found = find(db)
    if found is None:
        raise RuntimeError("the Bot Chat could not be created")
    return found


def admit(app: App, request: DeliveryId, text: str, cwd: str) -> Admitted:
    """Admit *text* into the Bot Chat of *app*'s profile under *request*; its agent answers it as it
    answers any message. Raises the registry's refusals (`BusyElsewhere`, `Reused`, shutting down)."""
    from hermes.rpc.methods import NewSession, Send
    from hermes.rpc.types import RequestId, SessionId

    services = app.services
    session = ensure(services.state)
    send = Send(session=SessionId(session), request=RequestId(request), text=text, mode="queue",
                create=NewSession(source=SOURCE, cwd=cwd), notice=True)
    receipt = services.live.send(send, lambda key: services.catalog.get(key) is not None)
    return Admitted(session, receipt.duplicate)
