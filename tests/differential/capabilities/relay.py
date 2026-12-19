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
from pathlib import Path
from typing import Any

from tests.integration.relay_connector_standin import GATEWAY_ID, SECRET, Connector

from capabilities.harness import Rig, Step
from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, ReplyTarget
from hermes.gateway.platforms import relay
from hermes.gateway.relay_links import RelayLinks
from hermes.gateway.types import Outcome, ids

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
}

MAIN = r'''
from gateway.config import PlatformConfig
from gateway.relay.adapter import RelayAdapter
from gateway.relay.descriptor import CONTRACT_VERSION, CapabilityDescriptor
from gateway.relay.ws_transport import WebSocketRelayTransport


async def make(case):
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
    raise AssertionError(op)
'''


def standin() -> Connector:
    return Connector()


def prepare(connector: Connector, step: Step, files: Path) -> None:
    if step.args.get("legacy"):
        connector.legacy(FRONTED)


def received(connector: Connector, step: Step) -> dict[str, Any]:
    def plain(action: dict[str, Any]) -> dict[str, Any]:
        empty = {"metadata": {}, "reply_to": None}
        return {k: v for k, v in action.items() if k not in empty or v != empty[k]}

    with connector.lock:
        hellos = [dict(frame) for frame in connector.hellos]
    return {"hellos": hellos, "actions": [plain(a) for a in connector.actions()]}


def ours(connector: Connector) -> relay.Relay:
    env = {"GATEWAY_RELAY_URL": connector.url, "GATEWAY_RELAY_ID": GATEWAY_ID, "GATEWAY_RELAY_SECRET": SECRET,
           "GATEWAY_RELAY_PLATFORMS": FRONTED, "GATEWAY_RELAY_BOT_IDS": json.dumps({FRONTED: {"botId": BOT}})}
    return relay.Relay(RelayLinks(connector.home, env, {}, launch=True), "default")


async def step_ours(adapter: relay.Relay, connector: Connector, step: Step, files: Path) -> dict[str, Any]:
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
            case _:
                raise AssertionError(step.op)
        await adapter.close()
    return result


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=standin, url=lambda c: c.url, main_setup=MAIN, ours=ours, chat=CHAT,
    received=received, prepare=prepare, connect=False, ours_step=step_ours,
)
