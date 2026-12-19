"""The cron targets that are not chats, as the gateway's scheduler lanes (`hermes.gateway.cron_host.Lane`):
`bot-chat[:<profile>]`, `inbox` and `room:<id>[@<profile>]`, each given the run's `Report`.

A target names a profile (the job's own unless the token names another). The gateway reaches a
profile only when it serves it (`Peers`): a profile it does not serve is a failed delivery that says
so, never "delivered", since nothing here can reach another process's registry.
"""
import asyncio
import functools
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cron.deliver import BOT_CHAT, INBOX, ROOM, Report, Sent, Target
from hermes.rpc import events as ev

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.cron_host import Lane
    from hermes.rpc.host import App

log = logging.getLogger("hermes.gateway.run")

type Peers = Callable[[str], App | None]
"""A profile's name -> its rpc app when this gateway serves that profile, else None."""


def lanes(home: Home, peers: Peers, cwd: Path) -> dict[str, Lane]:
    """The lanes of the profile at *home*; *cwd*: where a Bot Chat created here works (`main`: the
    user's home directory)."""
    return {BOT_CHAT: functools.partial(_bot_chat, home, peers, cwd),
            INBOX: functools.partial(_inbox, home, peers),
            "local": functools.partial(_local, home, peers),
            ROOM: functools.partial(_room, home, peers)}


def _served(home: Home, peers: Peers, name: str) -> App | str:
    """The app of profile *name*, or why it cannot be reached."""
    from hermes.core.home import InvalidProfileName, ProfileId, ProfileState

    try:
        profile = ProfileId.parse(name)
    except InvalidProfileName:
        return f"no profile named '{name}' on this machine"
    if not profile.is_default and home.store.state(profile) is not ProfileState.LIVE:
        return f"no profile named '{profile.name}' on this machine"
    app = peers(profile.name)
    if app is None:
        return f"profile '{profile.name}' is not served by this gateway, so nothing was delivered"
    return app


async def _bot_chat(home: Home, peers: Peers, cwd: Path, target: Target, report: Report) -> Sent:
    from hermes.gateway.bots.botchat import admit, cron_message, delivery_id

    name = target.chat_id or home.profile.name
    where = f"bot-chat delivery to profile '{target.chat_id or '(own)'}'"
    app = _served(home, peers, name)
    if isinstance(app, str):
        return Sent(False, f"{where} failed: {app}")
    if not report.execution:
        return Sent(False, f"{where} failed: the run has no execution id to deliver it once by")
    request = delivery_id(report.job_id, report.execution, app.services.home.profile.name)
    try:
        admitted = await asyncio.to_thread(admit, app, request, cron_message(report.job_name, report.output), cwd)
    except Exception as error:   # busy in another process, the id reused for other text, shutting down
        return Sent(False, f"{where} failed: {type(error).__name__}: {error}")
    log.info("Job '%s': Bot Chat %s %s (request %s)", report.job_id, name,
             "already had this run" if admitted.duplicate else "admitted the run", request)
    return Sent(True)


async def _inbox(home: Home, peers: Peers, target: Target, report: Report) -> Sent:
    from hermes.gateway.bots.inbox import file_run
    from hermes.rpc.handlers.records import session_ref

    app = peers(home.profile.name)
    if app is None:
        return Sent(False, "inbox: this profile is not served by this gateway")
    error = await asyncio.to_thread(file_run, app.services.state, report.session, report.job_id, report.job_name,
                                    report.output, time.time())
    if error is None and report.session is not None:
        await asyncio.to_thread(app.services.live.updated, session_ref(report.session))
    return Sent(error is None, error)


async def _local(home: Home, peers: Peers, target: Target, report: Report) -> Sent:
    """A creating chat receives the finished result as a note, even across restarts."""
    from hermes.gateway.bots.inbox import NoRoute, deliver_note

    where = f"local chat {target.chat_id}"   # `main`'s words for each outcome (`gateway/session_cron.py`)
    app = peers(home.profile.name)
    if app is None:
        return Sent(False, f"{where}: no gateway in this process owns its session")
    try:
        await asyncio.to_thread(deliver_note, app, target.chat_id, report)
    except NoRoute:
        return Sent(False, f"{where}: delivery refused: the chat has no committed route")
    except Exception as error:
        return Sent(False, f"{where}: delivery not confirmed: {error!r}")
    return Sent(True)


async def _room(home: Home, peers: Peers, target: Target, report: Report) -> Sent:
    from hermes.gateway.bots.rooms import Address, Post, Refused, gateway_id, post

    where = f"room:{target.chat_id}"
    address = Address.parse(target.chat_id)
    if address is None:
        return Sent(False, f"{where}: malformed room delivery target")
    app = _served(home, peers, address.profile or home.profile.name)
    if isinstance(app, str):
        return Sent(False, f"{where}: {app}")
    if not report.execution:
        return Sent(False, f"{where} delivery failed: the run has no execution id to post it once by")
    item = Post(address.room, report.job_id, report.job_name, report.execution, report.output, report.failure)
    try:
        seq, repeated = await asyncio.to_thread(post, app.services.state, gateway_id(home.root), item, time.time())
    except Refused as refused:
        return Sent(False, f"{where} delivery failed: {refused}")
    log.info("Job '%s': %s Group Chat %s (seq %s)", report.job_id,
             "already posted this run to" if repeated else "posted to", address.room, seq)
    if not repeated:   # an open page of the group shows the post now (main's groups.changed)
        app.services.streams.emit(None, ev.GroupsChanged(room_ids=(address.room,)))
    return Sent(True)
