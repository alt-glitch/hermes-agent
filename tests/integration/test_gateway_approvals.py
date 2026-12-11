"""A turn's approval question reaches the chat as `main`'s card, with buttons where the platform has
them, and a press (the button's data coming back as a message) or a typed word answers it once.

The real runtime (`_assemble.start`: ledger, router, rpc's live registry on a real `state.db`,
feeds) with the loopback adapter; only the agent is scripted: it asks for approval, waits for the
answer and replies with the decision.
"""
from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, Sender
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.rpc.host import Ended, Host, Job
from hermes.rpc.types import ApprovalPrompt, Message, MessageId, TextPart
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


class Asking:
    """Asks once per turn and answers with the decision it got."""

    def __init__(self, home: Path) -> None:
        self.db = open_state(home)
        self.answers: list[Any] = []

    def run(self, job: Job, host: Host) -> Ended:
        store, now = SessionStore(self.db), time.time()
        user = MessageRecord(role="user", content=job.text, timestamp=now, uid=job.request)
        created = store.row(job.session) is None
        if created:
            store.create(SessionRecord(id=job.session, source="loopback", model="m", started_at=now, cwd="/",
                                       profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                                       billing_provider="custom", billing_base_url="http://x"), user)
        else:
            store.append(job.session, user)
        host.begin(Message(id=MessageId(job.request), role="user", parts=(TextPart(text=job.text),),
                           created_at=now), created)
        answered = threading.Event()

        def settle(answer: Any) -> bool:
            self.answers.append(answer)
            answered.set()
            return True

        host.open_prompt(lambda pid: ApprovalPrompt(id=pid, turn=job.turn, call=None, title="dangerous command",
                                                    detail="rm -rf /tmp/x"), settle)
        answered.wait(10)
        decision = getattr(self.answers[-1], "decision", "none") if self.answers else "none"
        uid = f"a-{job.request}"
        store.append(job.session, MessageRecord(role="assistant", content=f"decided:{decision}",
                                                timestamp=time.time(), uid=uid))
        host.committed(Message(id=MessageId(uid), role="assistant", parts=(TextPart(text=f"decided:{decision}"),),
                               created_at=time.time()))
        return Ended("answered")


def _inbound(message: str, text: str) -> Inbound:
    return Inbound(chat=ChatRef("loopback", "c1", ChatType.DM), sender=Sender(id="u"), message_id=message, text=text,
                   at=0.0)


async def _until(check: Any, timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.02)


def test_an_approval_card_with_buttons_is_answered_by_a_press(tmp_path: Path) -> None:
    async def scenario() -> None:
        sent: list[Outbound] = []

        def record(_op: str, out: Outbound) -> None:
            sent.append(out)

        adapter = LoopbackAdapter(bot="bot", fate=record)
        engine = Asking(tmp_path)
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                  "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              {"loopback": {"home_channel": "c0"}}, {"loopback": {}}, engine=engine,
                              adapters={"loopback": adapter})
        try:
            await _until(lambda: running.runtime.platforms["loopback"].identity is not None)
            adapter.deliver(_inbound("m1", "clean up"))
            await _until(lambda: any(out.buttons for out in sent))
            card = next(out for out in sent if out.buttons)
            assert card.text.startswith("⚠️ **Hermes wants to run a command that needs your OK**\n\n```\nrm -rf /tmp/x")
            assert [[b.label for b in row] for row in card.buttons] == [["✅ Allow Once", "✅ Session"],
                                                                        ["✅ Always", "❌ Deny"]]
            adapter.deliver(_inbound("cb1", card.buttons[1][0].data))
            await _until(lambda: any(out.text == "decided:always" for out in sent))
            adapter.deliver(_inbound("cb1", card.buttons[0][0].data))   # the press redelivered: acts once
            await asyncio.sleep(0.3)
            assert len(engine.answers) == 1
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(scenario())
