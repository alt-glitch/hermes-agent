"""Microsoft Teams: both adapters on microsoft-teams-apps against `tests/integration/teams_standin.py` (Azure AD's
token endpoint and the Bot Framework connector, reached by name through the stand-in's CONNECT proxy with its own
CA, so `main`'s default service URL `https://smba.trafficmanager.net/teams/` is the one both sides post to).

`main`'s adapter is connected for real (its aiohttp server on a free port) from the site `main` installs its Teams
SDK into (`SITE`); its inbound is `_on_message` with the activity the SDK parsed. The rewrite's side is connected
and listens; an inbound activity is posted to its webhook signed with the stand-in's key.

Compared: every activity the connector received (conversation and body as the SDK serialised it), and what each
side returned; inbound: media kind, mime, the text the model reads and the file's bytes.
"""

import asyncio
import contextlib
import json
import os
import socket
from pathlib import Path
from typing import Any

from tests.integration.teams_standin import APP_ID, SECRET, TENANT, StandIn, activity, deliver
from tests.integration.waiting import until_async

from capabilities.harness import FILES, TYPING, Rig, Step, approval, file, inbound, linked, pictures
from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings, ReplyTarget
from hermes.gateway.platforms.teams import TeamsAdapter, create
from hermes.gateway.types import Outcome, ids

PLATFORM = "teams"
SITE = "/home/dev/workspaces/_refs/tmp/platforms/teams/site"
CONVERSATION = "a:1personal"
COMMAND, REASON = "rm -rf /tmp/build-cache", "recursive delete"

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:pictures": pictures(("photo.png", "a chart"), ("dance.gif", "a dance"), ("photo.jpg", "a cat")),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "typing": TYPING,
    "inbound:image": inbound("image/png", "photo.png", "look at this"),
    "inbound:audio": inbound("audio/mpeg", "song.mp3"),
    "inbound:video": inbound("video/mp4", "clip.mp4"),
    "inbound:document": inbound("application/pdf", "report.pdf", "the report"),
    # `main`'s own Adaptive Card: a bold title block, the command in a code block, the reason subtle, the timeout
    # line; "Allow Once", "Allow Session", "Always Allow", "Deny" with positive and destructive styles, verb
    # `hermes_approve`. Each button's `data` is compared as the choice it carries (the ids in it are minted).
    "buttons": Step("approval"),
}

MAIN = r'''
import asyncio, json, os, socket, sys
sys.path.append("/home/dev/workspaces/_refs/tmp/platforms/teams/site")
os.environ["HERMES_ALLOW_PRIVATE_URLS"] = "true"
from gateway.config import PlatformConfig
from plugins.platforms.teams.adapter import TeamsAdapter
from microsoft_teams.api import MessageActivity


def _port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def make(case):
    where = json.loads(case["url"])
    case["url"] = where["url"]
    os.environ.update(where["env"])
    adapter = TeamsAdapter(PlatformConfig(enabled=True, extra={
        "client_id": case["app"], "client_secret": case["secret"], "tenant_id": case["tenant"],
        "host": "127.0.0.1", "port": _port()}))
    adapter.set_authorization_check(lambda *a, **k: True)
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def inbound(adapter, case):
    seen = []

    async def capture(event):
        seen.append(event)
    adapter.handle_message = capture

    class Context:
        activity = MessageActivity.model_validate(
            json.loads(json.dumps(case["activity"]).replace("{url}", case["url"])))
        conversation_ref = None
    await adapter._on_message(Context())
    return seen[0]


async def custom(adapter, case):
    op = case["step"]["op"]
    if op == "approval":
        result = await adapter.send_exec_approval(case["chat"], case["command"], "agent:main:teams:dm:" + case["chat"],
                                                  description=case["reason"])
        return {"ok": result.success}
    raise AssertionError(op)
'''


class Teams(StandIn):
    """The stand-in; `route` sends this process's HTTPS to it (Azure AD, the connector) until `close`."""

    def __init__(self) -> None:
        super().__init__()
        self._saved: dict[str, str | None] | None = None

    def route(self) -> None:
        env = self.proxy_env()
        self._saved = {name: os.environ.get(name) for name in env}
        os.environ.update(env)

    def close(self) -> None:
        if self._saved is not None:
            for name, value in self._saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
        super().close()


def _activity_of(step: Step, url: str) -> dict[str, Any]:
    args = step.args
    return activity(args["text"], conversation=CONVERSATION, message_id="1700000000100", service_url=url,
                    attachments=[{"contentType": args["mime"], "contentUrl": f"{url}/files/{args['name']}",
                                  "name": args["name"]}])


def main_extra(step: Step) -> dict[str, Any]:
    extra: dict[str, Any] = {"app": APP_ID, "secret": SECRET, "tenant": TENANT, "command": COMMAND,
                             "reason": REASON}
    if step.op == "inbound":
        extra["activity"] = _activity_of(step, "{url}")
    return extra


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    if step.op == "inbound":
        standin.files[step.args["name"]] = FILES[step.args["name"]]


def received(standin: StandIn, step: Step) -> Any:
    with standin.lock:
        found = [(c, a) for c, a in standin.activities]
    return [(c, _decided(a)) for c, a in found] if step.op == "approval" else found


_MAIN_ACTIONS = {"approve_once": "once", "approve_session": "session", "approve_always": "always", "deny": "deny"}


def _decided(activity: Any) -> Any:
    """An approval card's buttons with the choice each carries in place of their `data` (`main`: the session
    key, a minted prompt id and `hermes_action`; the rewrite: the gateway's `ea:<choice>:<prompt>`)."""
    def action(item: dict[str, Any]) -> dict[str, Any]:
        data = item.get("data") or {}
        decides = _MAIN_ACTIONS.get(data.get("hermes_action", "")) or str(data.get("hermes_data", "")).split(":")[1]
        return {k: v for k, v in item.items() if k != "data"} | {"decides": decides}

    for attachment in activity.get("attachments", ()) if isinstance(activity, dict) else ():
        content = attachment.get("content")
        if isinstance(content, dict) and content.get("actions"):
            content["actions"] = [action(a) for a in content["actions"]]
    return activity


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def ours(standin: Teams) -> TeamsAdapter:
    standin.route()
    settings = PlatformSettings(PLATFORM, extra={
        "client_id": APP_ID, "tenant_id": TENANT, "host": "127.0.0.1", "port": _free_port(),
        "botframework_url": standin.url}, secrets={"TEAMS_CLIENT_SECRET": SECRET})
    return create(settings, Home.at(Path(__file__).parent))


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    seen: asyncio.Future[Inbound] = asyncio.get_running_loop().create_future()

    async def sink(found: Inbound) -> None:
        if not seen.done():
            seen.set_result(found)

    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        await until_async(lambda: _bound(adapter.port), why="the adapter's webhook server never bound its port")
        status, _answer = await asyncio.to_thread(deliver, adapter.port, _activity_of(step, standin.url),
                                                  standin.bearer())
        assert status == 200, status
        found = await asyncio.wait_for(seen, 30)
    finally:
        listening.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listening
    return found, await adapter.fetch(found.media[0], 1 << 20)


def _bound(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


async def step_ours(adapter: Any, standin: StandIn, step: Step, files: Path) -> dict[str, Any]:
    if step.op == "approval":
        result = await adapter.send(approval(ReplyTarget(RIG_CHAT), step.args.get("command", COMMAND), REASON))
        return {"ok": result.outcome is Outcome.OK}
    raise AssertionError(step.op)


RIG_CHAT = ChatRef(PLATFORM, ids.chat_id(CONVERSATION), ChatType.DM)
RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=Teams, url=lambda s: json.dumps({"url": s.url, "env": s.proxy_env()}),
    main_setup=MAIN, ours=ours, chat=RIG_CHAT, received=received, prepare=prepare, ours_inbound=read_inbound,
    main_extra=main_extra, ours_step=step_ours,
)
