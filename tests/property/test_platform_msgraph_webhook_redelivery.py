"""GD-04 (a redelivered event is one turn) for Microsoft Graph notifications: Graph retries a batch it got
no 2xx for, possibly regrouped with other notifications. However the batches are cut, each notification
reaches the gateway's ledger under the same (chat, message id), and two different notifications never
share one: an explicit `id` keys it, a notification without one is keyed by a digest of its content.

`main` remembered ids in memory only while a plugin pipeline was bound; the rewrite's ledger is durable.
Driven through the adapter's HTTP handler with the gateway's ledger as the sink.

Broken variant evidence: `_refs/tmp/platforms/broken/msgraph_webhook-GD-04.txt` (a notification without
an id keyed by its place in the batch).
"""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.gateway import ReplyTarget
from hermes.gateway.listener.server import Request
from hermes.gateway.inbound.ledger import Ledger
from hermes.gateway.platforms.msgraph_webhook import MSGraphWebhookAdapter
from hermes.gateway.types import Inbound

STATE = "s" * 32
NOTE = st.fixed_dictionaries(
    {"subscriptionId": st.sampled_from(["sub-1", "sub:2"]), "changeType": st.sampled_from(["created", "updated"]),
     "resource": st.sampled_from(["chats/19:x/messages/1", "chats/19:x/messages/2"]), "clientState": st.just(STATE)},
    optional={"id": st.sampled_from(["n-1", "n-2", "n:3"])})


def _admit(batches: list[list[dict[str, Any]]]) -> list[tuple[str, str]]:
    adapter = MSGraphWebhookAdapter(host="127.0.0.1", port=0, path="/msgraph/webhook", health="/health",
                                    client_state=STATE, resources=(), allowed=(), max_body=1 << 20, template="")
    with tempfile.TemporaryDirectory() as root:
        ledger = Ledger(Path(root) / "ledger.db")
        taken: list[tuple[str, str]] = []

        async def sink(inbound: Inbound) -> None:
            if ledger.admit("msgraph_webhook", "msgraph_webhook", inbound, ReplyTarget(inbound.chat),
                            keep=False) is not None:
                taken.append((inbound.chat.chat_id, inbound.message_id))

        async def run() -> None:
            for batch in batches:
                body = json.dumps({"value": batch}).encode()
                answer = await adapter._handle(Request("POST", "/msgraph/webhook", {}, {}, body, "127.0.0.1"), sink)
                assert answer.status == 202

        asyncio.run(run())
        ledger.close()
    return taken


@settings(max_examples=300, deadline=None)
@given(st.lists(NOTE, min_size=1, max_size=5), st.randoms())
def test_each_notification_is_admitted_once_however_batched(notes: list[dict[str, Any]], rng: Any) -> None:
    distinct = {json.dumps(n, sort_keys=True): n for n in notes}
    retry = list(notes)
    rng.shuffle(retry)
    cut = rng.randint(1, len(retry))
    taken = _admit([notes, retry[:cut], retry[cut:]] if cut < len(retry) else [notes, retry])
    assert len(taken) == len(set(taken))
    keys = {(f"msgraph:{n['subscriptionId']}", f"id:{n['id']}" if "id" in n else json.dumps(n, sort_keys=True))
            for n in distinct.values()}
    assert len(taken) == len(keys)
