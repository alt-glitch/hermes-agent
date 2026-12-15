"""Slack: both adapters on slack_sdk against `tests/integration/slack_standin.py` (Web API, files, Socket Mode).

`main`'s adapter is connected for real (slack-bolt's `AsyncApp`, Socket Mode through the stand-in's
`apps.connections.open`); slack_sdk has no setting for its API host, so `main`'s side points every
`AsyncBaseClient` at the stand-in in its own process, as `main_home.py`'s shim does; its file downloads
send the token only to Slack's CDN hosts over https (`file_urls.is_slack_file_url`), so that host list is
pointed at the stand-in's `/files-pri/` too, and private addresses are allowed by `main`'s own switch
(`HERMES_ALLOW_PRIVATE_URLS`); nothing else in `main`'s process changes. slack-bolt and
slack_sdk come from the site the platforms lead installed at `main`'s pins. The rewrite is given
`base_url`. A user's message (`user_says`, as Socket Mode delivers it) reaches `main`'s bolt handler
and the rewrite's `listen`.

Compared: the Web API calls that carry the capability (`CAPABILITY_METHODS`; `auth.test`,
`apps.connections.open`, `users.info`, `conversations.info` and the like are lookups), each with the
fields a user sees: channel, thread, text, blocks, reaction name, status line, the upload's file name and
length, the shared file's title and comment, the uploaded bytes (digest), the files downloaded for an
inbound message. File ids and message `ts` come from the stand-in's counters, the same on both sides'
fresh instances, so they are compared as they are. Inbound: one message with one file, compared on media
kind, mime, the text the model reads and the file's bytes.

`typing` and `reactions` act on the user's message as each gateway does: `main`'s `send_typing` with its
gateway's thread metadata for the event (`_thread_metadata_for_event`), the rewrite's `typing` on the
inbound's chat; `main`'s processing hooks against the rewrite's `react` calls.

Kept out (`PENDING`, compared and different, or no common action): see the notes there.

Different on purpose, and asserted: a picture the reply links is downloaded and uploaded on both sides;
`main` names it `image_<n>.<ext>` (its place in the reply's batch), the rewrite by the URL's file name
(`main`'s Matrix and Mattermost rule). `received` reads `main`'s batch name on a `linked` case as the
URL's file name.
"""

import asyncio
import contextlib
import re
from pathlib import Path
from typing import Any

from tests.integration.slack_standin import TEAM, StandIn

from capabilities.harness import DELETE, EDIT, FILES, REACT, Rig, Step, approval, digest, file, inbound, linked
from hermes.core.home import Home
from hermes.core.secret import Secret
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings, ReplyTarget
from hermes.gateway.platforms.slack import SlackAdapter, create
from hermes.gateway.types import Outcome, ids

PLATFORM = "slack"
BOT, APP = "xoxb-capabilities", "xapp-capabilities"
DM = "D1"
COMMAND, REASON = "rm -rf /tmp/build-cache", "recursive delete"
CAPABILITY_METHODS = frozenset({"chat.postMessage", "chat.update", "chat.delete", "reactions.add",
                                "reactions.remove", "agents.sessions.setStatus", "assistant.threads.setStatus",
                                "files.getUploadURLExternal", "files.completeUploadExternal"})
_FIELDS = ("channel", "channel_id", "thread_ts", "ts", "text", "blocks", "name", "timestamp", "status", "filename",
           "length", "files", "initial_comment")

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "edit": EDIT,
    "delete": DELETE,
    "typing": Step("thread_typing"),
    "reactions": REACT,
    "inbound:image": inbound("image/png", "photo.png", "look at this"),
    "inbound:voice": inbound("audio/ogg", "voice.ogg"),
    "inbound:video": inbound("video/mp4", "clip.mp4"),
    "inbound:document": inbound("application/pdf", "report.pdf", "the report"),
    "buttons": Step("approval"),
}
# Compared, and different, or no common action: kept out of `CASES` (the plan's notes).
PENDING = {
    # `main`'s row is `create_handoff_thread` (a new thread for a session handed off from the CLI); the
    # rewrite has no such action (it answers in the thread a message came from).
    "threads": Step("handoff"),
}

MAIN = r'''
import asyncio, os, sys
sys.path.append("/home/dev/workspaces/_refs/tmp/platforms/slack/site")
os.environ.update({"SLACK_APP_TOKEN": "xapp-capabilities", "SLACK_ALLOWED_USERS": "U1",
                   "HERMES_ALLOW_PRIVATE_URLS": "true"})
import slack_sdk.web.async_base_client as _base

API = {"url": None, "files": None}
_init = _base.AsyncBaseClient.__init__


def _pointed(self, *args, **kwargs):
    _init(self, *args, **kwargs)
    if self.base_url == "https://slack.com/api/":
        self.base_url = API["url"]


_base.AsyncBaseClient.__init__ = _pointed

from gateway.config import PlatformConfig
from gateway.platforms.base import ProcessingOutcome, _thread_metadata_for_event
import plugins.platforms.slack.adapter as _slack
from plugins.platforms.slack.adapter import SlackAdapter

_cdn = _slack.is_slack_file_url


def _file_host(url):
    return url.startswith(API["files"]) or _cdn(url)


_slack.is_slack_file_url = _file_host


async def make(case):
    API["url"], API["files"] = case["url"] + "/api/", case["url"] + "/files-pri/"
    adapter = SlackAdapter(PlatformConfig(enabled=True, token="xoxb-capabilities", extra={}))
    adapter.set_authorization_check(lambda *a, **k: True)
    adapter.seen = asyncio.get_running_loop().create_future()

    async def capture(event):
        if not adapter.seen.done():
            adapter.seen.set_result(event)
    adapter.handle_message = capture
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def react(adapter, case):
    event = await asyncio.wait_for(adapter.seen, 30)
    await adapter.on_processing_start(event)
    await adapter.on_processing_complete(event, ProcessingOutcome.SUCCESS)


async def inbound(adapter, case):
    return await asyncio.wait_for(adapter.seen, 30)


async def custom(adapter, case):
    op = case["step"]["op"]
    if op == "thread_typing":
        event = await asyncio.wait_for(adapter.seen, 30)
        await adapter.send_typing(event.source.chat_id, metadata=_thread_metadata_for_event(event))
        return {"ok": True}
    if op == "approval":
        result = await adapter.send_exec_approval(case["chat"], case["command"], "agent:main:slack:dm:D1",
                                                  description=case["reason"])
        return {"ok": result.success}
    raise AssertionError(op)
'''


def _file_url(standin: StandIn, name: str) -> str:
    return f"{standin.url}/files-pri/{TEAM}-F9/{name}"


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    if step.op in ("react", "thread_typing"):
        standin.user_says("thanks!", channel=DM)
    elif step.op == "inbound":
        args = step.args
        url = _file_url(standin, args["name"])
        standin.files[url.removeprefix(standin.url)] = FILES[args["name"]]
        standin.user_says(args["text"], channel=DM, files=[{
            "id": "F9", "name": args["name"], "title": args["name"], "mimetype": args["mime"],
            "filetype": args["name"].rsplit(".", 1)[-1], "size": len(FILES[args["name"]]),
            "url_private": url, "url_private_download": url}])


def _call(method: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"method": method, **{key: args[key] for key in _FIELDS if args.get(key) not in (None, "")}}


def received(standin: StandIn, step: Step) -> dict[str, Any]:
    with standin.lock:
        calls = list(standin.calls)
        uploads = {key: digest(data) for key, data in standin.uploads.items()}
        downloads = [path for path, _token in standin.downloads]
    seen = [_call(method, args) for method, args in calls if method in CAPABILITY_METHODS]
    if step.op == "linked":
        seen = [_batch_named(call, step.args["name"]) for call in seen]
    if step.op == "approval":
        seen = [_decided(call) for call in seen]
    return {"calls": seen, "uploads": uploads, "downloads": downloads}


_MAIN_ACTIONS = {"hermes_approve_once": "once", "hermes_approve_session": "session",
                 "hermes_approve_always": "always", "hermes_deny": "deny"}


def _decided(call: dict[str, Any]) -> dict[str, Any]:
    """An approval card's buttons with what each decides in place of the ids each side mints (`main`: the
    action id names the choice and the value is the session key; the rewrite: the value is the gateway's
    `ea:<choice>:<prompt>`)."""
    def button(element: dict[str, Any]) -> dict[str, Any]:
        value = str(element.get("value", ""))
        decision = _MAIN_ACTIONS.get(str(element.get("action_id"))) or value.split(":")[1]
        return {k: v for k, v in element.items() if k not in ("action_id", "value")} | {"decides": decision}

    blocks = [block | {"elements": [button(e) for e in block["elements"]]} if block.get("type") == "actions"
              else block for block in call.get("blocks", ())]
    return call | {"blocks": blocks} if blocks else call


_BATCH_NAME = re.compile(r"image_\d+\.(?:png|jpg|gif|webp)")


def _batch_named(call: dict[str, Any], name: str) -> dict[str, Any]:
    def named(value: Any) -> Any:
        if isinstance(value, str) and _BATCH_NAME.fullmatch(value):
            return name
        if isinstance(value, dict):
            return {k: named(v) for k, v in value.items()}
        if isinstance(value, list):
            return [named(v) for v in value]
        return value

    return named(call)


def ours(standin: StandIn) -> SlackAdapter:
    settings = PlatformSettings(PLATFORM, token=Secret(BOT), extra={"base_url": f"{standin.url}/api"},
                                secrets={"SLACK_APP_TOKEN": APP})
    return create(settings, Home.at(Path(__file__).parent))


async def _first(adapter: Any) -> Inbound:
    seen: asyncio.Future[Inbound] = asyncio.get_running_loop().create_future()

    async def sink(inbound: Inbound) -> None:
        if not seen.done():
            seen.set_result(inbound)

    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        return await asyncio.wait_for(seen, 30)
    finally:
        listening.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listening


async def seen(adapter: Any, standin: StandIn) -> Inbound:
    return await _first(adapter)


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    found = await _first(adapter)
    return found, await adapter.fetch(found.media[0], 1 << 20)


async def step_ours(adapter: Any, standin: StandIn, step: Step, files: Path) -> dict[str, Any]:
    match step.op:
        case "thread_typing":
            await adapter.typing((await _first(adapter)).chat)
            return {"ok": True}
        case "approval":
            result = await adapter.send(approval(ReplyTarget(RIG_CHAT), step.args.get("command", COMMAND), REASON))
            return {"ok": result.outcome is Outcome.OK}
    raise AssertionError(step.op)


RIG_CHAT = ChatRef(PLATFORM, ids.chat_id(DM), ChatType.DM)
RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=lambda: StandIn(BOT, APP), url=lambda s: s.url, main_setup=MAIN,
    ours=ours, chat=RIG_CHAT, received=received, prepare=prepare, ours_inbound=read_inbound, ours_seen=seen,
    ours_step=step_ours, main_extra=lambda step: {"command": COMMAND, "reason": REASON},
)
