"""Team Gateway relay: `main`'s `RelayAdapter` (its `WebSocketRelayTransport`) and the rewrite's `platforms/relay.py`
against `tests/integration/relay_connector_standin.py`, a connector speaking main's contract on a real WebSocket.

Compared: the `hello` frames each gateway sends, and the `action` of every `outbound` frame the connector received
(`metadata` left out where it is empty and `reply_to` where it is null: absent and empty mean the same on the
wire), and what each side returned. The outer frame differs by design: the rewrite names the platform and bot on
every `outbound` (one socket fronts several bots; main's single-identity frames leave them to the connector).

Each op runs twice: with the connector advertising its ops (`supported_ops`), and as a connector predating that
field (`:legacy`), which takes only send, edit, typing and follow_up: a `delete` is then not sent at all.
"""

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from tests.integration.relay_connector_standin import GATEWAY_ID, OPS, SECRET, Connector, descriptor

from capabilities.harness import Rig, Step, approval, digest
from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, ReplyTarget
from hermes.gateway.platforms import BY_NAME, relay
from hermes.gateway.relay_links import RelayLinks
from hermes.gateway.types import MediaKind, Outcome, OutFile, ids

PLATFORM = "relay"
FRONTED = "telegram"
BOT = "bot-1"
CHAT = ChatRef(FRONTED, ids.chat_id("common"), ChatType.DM)


def _op(op: str, legacy: bool = False, **args: Any) -> Step:
    return Step(f"relay_{op}", {"legacy": legacy, **args})


CASES = {
    "edit": _op("edit", text="Working on it", edit="Done: **all** good"),
    "edit:legacy": _op("edit", True, text="Working on it", edit="Done: **all** good"),
    "delete": _op("delete", text="a preview to remove"),
    "delete:legacy": _op("delete", True, text="a preview to remove"),
    "typing": _op("typing"),
    "typing:legacy": _op("typing", True),
    "drafts": _op("draft", drafts=True, id=7, text="Thinking about **it**"),
    "drafts:legacy": _op("draft", True, id=7, text="Thinking about **it**"),
    "reactions": _op("react"),
    "reactions:legacy": _op("react", True),
    "outbound:image": _op("file", kind="image", name="photo.png"),
    "outbound:voice": _op("file", kind="voice", name="voice.ogg"),
    "outbound:video": _op("file", kind="video", name="clip.mp4"),
    "outbound:document": _op("file", kind="document", name="report.pdf"),
    # The approval card as a `prompt` (main's base card, its four choices as options); past the 1500-unit preview the
    # command is first sent whole; with ``` in it that cannot be, so only Deny is offered (#62359).
    "buttons": _op("approval", command="rm -rf /tmp/scratch", reason="recursive delete"),
    "buttons:long": _op("approval", command="echo " + "x" * 1800, reason="long"),
    "buttons:deny-only": _op("approval", command="echo ```" + "y" * 1800, reason="long"),
}

MAIN = r'''
import os
from types import SimpleNamespace
from urllib.parse import quote
from gateway.config import PlatformConfig
from gateway.platforms.base import ProcessingOutcome
from gateway.relay.adapter import RelayAdapter
from gateway.relay.descriptor import CONTRACT_VERSION, CapabilityDescriptor
from gateway.relay.ws_transport import WebSocketRelayTransport


async def make(case):
    # main's media client reads the relay's address and enrolment from here (gateway/relay/__init__.py)
    os.environ.update({"GATEWAY_RELAY_URL": case["url"], "GATEWAY_RELAY_ID": "fixture",
                       "GATEWAY_RELAY_SECRET": "private-token", "GATEWAY_RELAY_PLATFORMS": "telegram",
                       "GATEWAY_RELAY_BOT_IDS": '{"telegram": {"botId": "bot-1"}}'})
    placeholder = CapabilityDescriptor(
        contract_version=CONTRACT_VERSION, platform="telegram", label="Relay", max_message_length=4096,
        supports_draft_streaming=False, supports_edit=True, supports_threads=False, markdown_dialect="plain",
        len_unit="chars")
    transport = WebSocketRelayTransport(case["url"], "telegram", "bot-1", identities=[("telegram", "bot-1")],
                                        gateway_id="fixture", upgrade_secret="private-token")
    adapter = RelayAdapter(PlatformConfig(enabled=True), placeholder, transport=transport)
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def custom(adapter, case):
    chat, args, op = case["chat"], case["step"]["args"], case["step"]["op"]
    if op == "relay_edit":
        sent = await adapter.send(chat, args["text"])
        edited = await adapter.edit_message(chat, sent.message_id, args["edit"])
        return {"ok": sent.success and edited.success}
    if op == "relay_delete":
        sent = await adapter.send(chat, args["text"])
        return {"ok": sent.success and await adapter.delete_message(chat, sent.message_id)}
    if op == "relay_typing":
        await adapter.send_typing(chat)
        return {"ok": True}
    if op == "relay_draft":
        try:
            return {"ok": (await adapter.send_draft(chat, args["id"], args["text"])).success}
        except NotImplementedError:   # the connector does not advertise drafts
            return {"ok": False}
    if op == "relay_react":   # the processing acks on the user's message (its platform picks the emoji)
        event = SimpleNamespace(message_id="m-in", source=SimpleNamespace(chat_id=chat, platform="telegram"))
        await adapter.on_processing_start(event)
        await adapter.on_processing_complete(event, ProcessingOutcome.SUCCESS)
        return {"ok": True}
    if op == "relay_approval":   # what the runner calls for a pending approval (`send_exec_approval`)
        result = await adapter.send_exec_approval(chat, args["command"], "agent:main:telegram:dm:common",
                                                  description=args["reason"])
        return {"ok": result.success}
    if op == "relay_file":   # as the harness drives every platform's files (its MAIN_DRIVER "file")
        path, kind = os.path.join(case["files"], args["name"]), args["kind"]
        if kind == "image":
            result = await adapter.send_multiple_images(chat_id=chat, images=[("file://" + quote(path), "")],
                                                        metadata={})
            return {"ok": True if result is None else result.success}
        if kind == "voice":
            result = await adapter.send_voice(chat_id=chat, audio_path=path, metadata={})
        elif kind == "video":
            result = await adapter.send_video(chat_id=chat, video_path=path, metadata={})
        else:
            result = await adapter.send_document(chat_id=chat, file_path=path, metadata={})
        return {"ok": result.success}
    raise AssertionError(op)
'''


def standin() -> Connector:
    return Connector()


def prepare(connector: Connector, step: Step, files: Path) -> None:
    if step.args.get("legacy"):
        connector.legacy(FRONTED)
    elif step.args.get("drafts"):
        connector.descriptors[FRONTED] = descriptor(FRONTED, supports_draft_streaming=True,
                                                    supported_ops=[*OPS, "draft"])


def received(connector: Connector, step: Step) -> dict[str, Any]:
    def plain(action: dict[str, Any]) -> dict[str, Any]:
        empty = {"metadata": {}, "reply_to": None}
        return {k: v for k, v in action.items() if k not in empty or v != empty[k]}

    def minted(action: dict[str, Any]) -> dict[str, Any]:   # a prompt's id is random: compare its shape
        if action.get("op") == "prompt":
            assert re.fullmatch(r"[0-9a-f]{6}\.[0-9a-f]{8}", str(action["prompt_id"])), action
            action = {**action, "prompt_id": "<nonce>.<8 hex>"}
        return action

    def named(action: dict[str, Any]) -> dict[str, Any]:   # an upload's id is random: compare what it holds
        source = str(action.get("source_url", ""))
        if source.startswith(f"{connector.url}/relay/media/"):
            name, kind, data = connector.uploads[source.rsplit("/", 1)[1]]
            action = {**action, "source_url": [name, kind, digest(data)]}
        return action

    with connector.lock:
        hellos = [dict(frame) for frame in connector.hellos]
    return {"hellos": hellos, "actions": [minted(named(plain(a))) for a in connector.actions()]}


def ours(connector: Connector) -> relay.Relay:
    env = {"GATEWAY_RELAY_URL": connector.url, "GATEWAY_RELAY_ID": GATEWAY_ID, "GATEWAY_RELAY_SECRET": SECRET,
           "GATEWAY_RELAY_PLATFORMS": FRONTED, "GATEWAY_RELAY_BOT_IDS": json.dumps({FRONTED: {"botId": BOT}})}
    return relay.Relay(RelayLinks(connector.home, env, {}, launch=True), "default")


async def step_ours(adapter: Any, connector: Connector, step: Step, files: Path) -> dict[str, Any]:
    async def sink(found: Inbound) -> None:
        return None

    target, args = ReplyTarget(CHAT), step.args
    await adapter.connect()
    async with asyncio.TaskGroup() as group:
        group.create_task(adapter.listen(sink))
        match step.op:
            case "relay_edit":
                sent = await adapter.send(Outbound(target, args["text"]))
                assert sent.message_id is not None, sent
                edited = await adapter.edit(sent.message_id, Outbound(target, args["edit"]))
                result = {"ok": sent.outcome is Outcome.OK and edited.outcome is Outcome.OK}
            case "relay_delete":
                sent = await adapter.send(Outbound(target, args["text"]))
                assert sent.message_id is not None, sent
                result = {"ok": sent.outcome is Outcome.OK and await adapter.delete(CHAT, sent.message_id)}
            case "relay_typing":
                await adapter.typing(CHAT)
                result = {"ok": True}
            case "relay_draft":
                result = {"ok": (await adapter.draft(target, str(args["id"]), args["text"])).outcome is Outcome.OK}
            case "relay_react":
                working, done, _failed = BY_NAME[FRONTED].reactions or ("", "", "")
                await adapter.react(CHAT, ids.platform_message_id("m-in"), working)
                await adapter.react(CHAT, ids.platform_message_id("m-in"), done)
                result = {"ok": True}
            case "relay_approval":
                sent = await adapter.send(approval(target, args["command"], args["reason"]))
                result = {"ok": sent.outcome is Outcome.OK}
            case "relay_file":
                file = OutFile(str(files / args["name"]), MediaKind(args["kind"]))
                result = {"ok": (await adapter.send(Outbound(target, native=file))).outcome is Outcome.OK}
            case _:
                raise AssertionError(step.op)
        await adapter.close()
    return result


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=standin, url=lambda c: c.url, main_setup=MAIN, ours=ours, chat=CHAT,
    received=received, prepare=prepare, connect=False, ours_step=step_ours,
)
