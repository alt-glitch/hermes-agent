"""A profile's canonical Bot Chat: the conversation titled `Bot Chat`, found by its title, created when
missing as `main`'s delivery door created it, and a message admitted into it once per `DeliveryId`.

The Bot Chat's identity is its title (`main`'s contract: the desktop's Agents view, `message_agent`
and cron all address it so); the session id behind the title is looked up at each delivery, so a
retired Bot Chat makes the next delivery create a new one. The title is unique in `state.db`, which
is what makes creation safe against a desktop or a second delivery creating it at the same moment:
the lookup and creation share one immediate transaction.

A message is admitted through the profile's rpc registry (`turn.send` with `notice`), under a
request id that is a pure function of what is delivered (`delivery_id`). The registry stores that id
before the turn runs and answers a second send of it as a duplicate, so a retried delivery, or one
repeated after a restart, never puts the message in twice.
"""
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NewType

from hermes.core.ids import SessionId
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import RequestId
from hermes.store import bot_chat
from hermes.store.bot_chat import find as find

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
    session: SessionId
    duplicate: bool   # this delivery was admitted before: nothing new was put in


def ensure(db: Database) -> SessionId:
    """Use the same profile registry as an interactive open."""
    return bot_chat.ensure(db, source=SOURCE).root


def admit(app: App, request: DeliveryId, text: str, cwd: Path, *, session: SessionId | None = None) -> Admitted:
    """Admit *text* into the Bot Chat of *app*'s profile (or into *session*) under *request*; its agent answers
    it as it answers any message. Raises the registry's refusals (`BusyElsewhere`, `Reused`, shutting down)."""
    services = app.services
    session = session or ensure(services.state)
    send = Send(session=session, request=RequestId(request), text=text, mode="queue",
                create=NewSession(source=SOURCE, cwd=str(cwd)), notice=True)
    receipt = services.live.send(send, lambda key: services.catalog.get(key) is not None)
    return Admitted(session, receipt.duplicate)
