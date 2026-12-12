"""A turn's approval question reaches the chat as `main`'s card, with buttons where the platform has
them, and a press (the button's data coming back as a message) or a typed word answers it once.

The real runtime (`_assemble.start`: ledger, router, rpc's live registry on a real `state.db`,
feeds) with the loopback adapter; only the agent is scripted: it asks for approval, waits for the
answer and replies with the decision.
"""

import asyncio
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, Sender
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.types import ChatId, PlatformMessageId, UserId
from hermes.rpc.host import Ended, Host, Job
from hermes.rpc.types import (
    ApprovalPrompt,
    ClarifyAnswer,
    ClarifyPrompt,
    ClarifyQuestion,
    Message,
    MessageId,
    PromptId,
    TextPart,
    TurnId,
)
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


class Asking:
    """Asks once per turn and answers with the decision it got."""

    def __init__(self, home: Path) -> None:
        self.db = open_state(home)
        self.answers: list[Any] = []

    def question(self, pid: PromptId, turn: TurnId) -> ApprovalPrompt | ClarifyPrompt:
        return ApprovalPrompt(id=pid, turn=turn, call=None, title="dangerous command", detail="rm -rf /tmp/x")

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

        host.open_prompt(lambda pid: self.question(pid, job.turn), settle)
        answered.wait(10)
        decision = getattr(self.answers[-1], "decision", "none") if self.answers else "none"
        uid = f"a-{job.request}"
        store.append(job.session, MessageRecord(role="assistant", content=f"decided:{decision}",
                                                timestamp=time.time(), uid=uid))
        host.committed(Message(id=MessageId(uid), role="assistant", parts=(TextPart(text=f"decided:{decision}"),),
                               created_at=time.time()))
        return Ended("answered")


def _inbound(message: str, text: str) -> Inbound:
    return Inbound(chat=ChatRef("loopback", ChatId("c1"), ChatType.DM), sender=Sender(id=UserId("u")),
                   message_id=PlatformMessageId(message), text=text, at=0.0)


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


@pytest.mark.parametrize("case", ["confirm", "clarify", "button", "typed", "plain", "deny_only"])
def test_an_unoffered_choice_never_answers_or_dismisses_a_question(tmp_path: Path, case: str) -> None:
    class Restricted(Asking):
        def question(self, pid: PromptId, turn: TurnId) -> ApprovalPrompt | ClarifyPrompt:
            self.prompt = pid
            if case == "clarify":
                return ClarifyPrompt(id=pid, turn=turn, questions=(ClarifyQuestion(id="q", question="Which color?"),))
            return ApprovalPrompt(id=pid, turn=turn, call=None, title="Review the change", detail="AGENTS.md",
                                  choices=("deny",) if case == "deny_only" else ("once", "deny"))

    async def scenario() -> None:
        sent: list[Outbound] = []
        adapter = LoopbackAdapter(bot="bot", fate=lambda _op, out: sent.append(out))
        adapter.caps = replace(adapter.caps, buttons=case not in ("plain", "deny_only"))
        engine = Restricted(tmp_path)
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                  "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              {"loopback": {"home_channel": "c0"}}, {"loopback": {}}, engine=engine,
                              adapters={"loopback": adapter})

        async def send(index: str, text: str) -> Outbound:
            sent.clear()
            adapter.deliver(_inbound(index, text))
            await _until(lambda: bool(sent))
            return sent[0]

        try:
            await _until(lambda: running.runtime.platforms["loopback"].identity is not None)
            if case == "confirm":
                card = await send("start", "/new")
                confirmation = card.buttons[0][0].data.split(":")[-1]
                result = await send("invalid", f"sc:unsupported:{confirmation}")
                assert result.text == "Invalid choice."
                assert (await send("cancel", "/cancel")).text == "🟡 /new cancelled. Conversation unchanged."
                return
            card = await send("start", "request")
            if case == "deny_only":
                assert "/approve" not in card.text and "/deny" in card.text
                assert (await send("invalid", "/approve")).text == "Invalid choice."
                assert not engine.answers
                assert (await send("valid", "/deny")).text == "decided:deny"
                return
            if case == "plain":
                assert "/approve session" not in card.text and "/approve always" not in card.text
                assert "/approve" in card.text and "/deny" in card.text
            if case == "button":
                assert [b.data.split(":")[1] for row in card.buttons for b in row] == ["once", "deny"]
            invalid = "/approve session" if case in ("typed", "plain") else f"ea:always:{engine.prompt}"
            assert (await send("invalid", invalid)).text == "Invalid choice."
            assert not engine.answers
            if case == "clarify":
                await send("valid", "blue")
                assert engine.answers == [ClarifyAnswer(answers={"q": "blue"})]
            else:
                assert (await send("valid", "/approve")).text == "decided:once"
                assert len(engine.answers) == 1
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(scenario())
