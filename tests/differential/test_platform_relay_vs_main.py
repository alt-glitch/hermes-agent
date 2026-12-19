"""The Team Gateway relay's negotiated profile and its text replies: `main`'s `RelayAdapter` (with its
`WebSocketRelayTransport`) and the rewrite's `platforms/relay.py`, each dialing the same kind of connector
(`tests/integration/relay_connector_standin.py`) that advertises one descriptor per run.

Compared per descriptor: the `hello` each gateway sends; the limit replies are cut to (`max_message_length`; 0, a
negative or a non-number is the contract's 4096, as `main`'s `CapabilityDescriptor.from_json` reads it) and how
length is counted (`len_unit`: "😀" is two UTF-16 units, one character); and a reply to a message in a thread
as the connector receives it (`send`: chat, content, `reply_to`, the thread in `metadata`).

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""

import asyncio
from typing import Any

from baseline import requires_baseline, run_baseline
from capabilities import relay as rig
from tests.integration.relay_connector_standin import Connector, descriptor

from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, ReplyTarget
from hermes.gateway.types import Outcome, ids

PROBE = "😀ab"
VARIANTS: list[dict[str, Any]] = [
    {"max_message_length": 4096, "len_unit": "chars"},
    {"max_message_length": 2000, "len_unit": "utf16"},
    {"max_message_length": 39000, "len_unit": "chars", "supports_edit": False},
    {"max_message_length": 0, "len_unit": "chars"},
    {"max_message_length": -5, "len_unit": "utf16"},
    {"max_message_length": "lots", "len_unit": "chars"},
]

_CODE = rig.MAIN + r'''
import asyncio, json, sys


async def one(case):
    adapter = await make(case)
    try:
        sent = await adapter.send("common", "a **reply**", reply_to="m0", metadata={"thread_id": "t1"})
        return {"limit": adapter.MAX_MESSAGE_LENGTH, "measured": adapter.message_len_fn("''' + PROBE + r'''"),
                "ok": sent.success}
    finally:
        await close(adapter)


async def run(cases):
    return [await one(case) for case in cases]

print(json.dumps(asyncio.run(run(json.load(sys.stdin)))))
'''


def _connector(variant: dict[str, Any]) -> Connector:
    connector = Connector()
    connector.descriptors[rig.FRONTED] = descriptor(rig.FRONTED, **variant)
    return connector


async def _ours(connector: Connector) -> dict[str, Any]:
    async def sink(found: Inbound) -> None:
        return None

    adapter = rig.ours(connector)
    chat = ChatRef(rig.FRONTED, ids.chat_id("common"), ChatType.DM, thread_id=ids.thread_id("t1"))
    await adapter.connect()
    async with asyncio.TaskGroup() as group:
        group.create_task(adapter.listen(sink))
        sent = await adapter.send(Outbound(ReplyTarget(chat, ids.platform_message_id("m0")), "a **reply**"))
        await adapter.close()
    return {"limit": adapter.caps.max_len, "measured": adapter.caps.length.measure(PROBE),
            "ok": sent.outcome is Outcome.OK}


@requires_baseline
def test_relay_profile_and_replies_as_mains() -> None:
    theirs_connectors = [_connector(v) for v in VARIANTS]
    try:
        theirs = run_baseline(_CODE, [{"url": c.url} for c in theirs_connectors])
        theirs_seen = [rig.received(c, rig.CASES["typing"]) for c in theirs_connectors]
    finally:
        for connector in theirs_connectors:
            connector.close()
    for variant, expected, expected_seen in zip(VARIANTS, theirs, theirs_seen, strict=True):
        connector = _connector(variant)
        try:
            ours = asyncio.run(_ours(connector))
            seen = rig.received(connector, rig.CASES["typing"])
        finally:
            connector.close()
        assert ours == expected, variant
        assert seen == expected_seen, variant
