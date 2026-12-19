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
from hermes.gateway import ChatRef, ChatType, Inbound, OutApproval, Outbound, Sender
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
    SecretPrompt,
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
            # the same card's words, for an adapter that draws it in its own markup (Telegram's HTML card)
            assert isinstance(card.native, OutApproval) and card.native.command.startswith("rm -rf /tmp/x")
            assert (card.native.header, card.native.reason_label) == (
                "Hermes wants to run a command that needs your OK", "Why it was flagged")
            # `main`'s base labels for an adapter that draws no card of its own, two to a row; the choices carry
            # the same presses for one that does
            assert [[b.label for b in row] for row in card.buttons] == [["Allow Once", "Allow Session"],
                                                                        ["Always Allow", "Deny"]]
            assert [(c.decision.value, c.button) for c in card.native.choices] == [
                (d, b) for d, b in zip(("once", "session", "always", "deny"),
                                       [b for row in card.buttons for b in row], strict=True)]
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
                assert (await send("valid", "/deny")).text == "❌ Command denied."   # `main`'s confirmation first
                await _until(lambda: any(out.text == "decided:deny" for out in sent))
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
                assert (await send("valid", "/approve")).text == "✅ Command approved. The agent is resuming..."
                await _until(lambda: any(out.text == "decided:once" for out in sent))
                assert len(engine.answers) == 1
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(scenario())


QUESTIONS = (ClarifyQuestion(id="q0", question="Which colour?", choices=("Red (Recommended)", "Blue")),
             ClarifyQuestion(id="q1", question="Your name?"),
             ClarifyQuestion(id="q2", question="Where?", choices=("staging", "prod"), multi_select=True))


class Clarifying(Asking):
    def __init__(self, home: Path) -> None:
        super().__init__(home)
        self.texts: list[str] = []

    def question(self, pid: PromptId, turn: TurnId) -> ApprovalPrompt | ClarifyPrompt:
        return ClarifyPrompt(id=pid, turn=turn, questions=QUESTIONS)

    def run(self, job: Job, host: Host) -> Ended:
        self.texts.append(job.text)
        return super().run(job, host)


def _clarifying(tmp_path: Path, steps: Any, engine_type: type[Clarifying] = Clarifying) -> None:
    async def scenario() -> None:
        sent: list[Outbound] = []
        adapter = LoopbackAdapter(bot="bot", fate=lambda _op, out: sent.append(out))
        engine = engine_type(tmp_path)
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                  "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              {"loopback": {"home_channel": "c0"}, "display": {"busy_input_mode": "queue"}},
                              {"loopback": {}}, engine=engine, adapters={"loopback": adapter})

        async def send(index: str, text: str) -> list[str]:
            """*text* from the user and what the chat showed for it (once something shows)."""
            sent.clear()
            adapter.deliver(_inbound(index, text))
            await _until(lambda: bool(sent))
            return [out.text for out in sent]

        try:
            await _until(lambda: running.runtime.platforms["loopback"].identity is not None)
            await steps(send, engine, sent, adapter)
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(scenario())


def test_a_clarify_puts_its_questions_one_at_a_time(tmp_path: Path) -> None:
    """Harness 45, `main`'s chat clarify (`run_turn_runner._ask_clarify_question`, one card per question): each
    reply answers the question on screen only, then the next is put; a number that picks nothing waits for
    another try without a word; the last answer goes back with every answer."""
    async def steps(send: Any, engine: Clarifying, sent: list[Outbound], adapter: LoopbackAdapter) -> None:
        shown = await send("m1", "start")
        assert len(shown) == 1 and shown[0].startswith("❓ Which colour?\n  1. Red (Recommended)\n  2. Blue")
        adapter.deliver(_inbound("m2", "7"))             # out of range: the question waits, nothing is said
        assert await send("m3", "red") == ["❓ Your name?\nReply \"skip\" to skip this question."]
        assert (await send("m4", "skip"))[0].startswith("❓ Where?\n  1. staging\n  2. prod")
        assert await send("m5", "2, 1") == ["decided:none"]
        assert engine.answers == [ClarifyAnswer(answers={"q0": "Red (Recommended)", "q1": None,
                                                         "q2": ("prod", "staging")})]
        assert engine.texts == ["start"]

    _clarifying(tmp_path, steps)


def test_prose_withdraws_a_clarify_and_takes_over_the_turn(tmp_path: Path) -> None:
    """A message that answers nothing on screen (`main`: TEXT_REJECTED_PROSE) withdraws the question, keeps what
    was answered, and cuts into the turn whatever the busy mode (`_clarify_superseded`): here the busy mode is
    queue, and the message still becomes the next turn at once."""
    async def steps(send: Any, engine: Clarifying, sent: list[Outbound], adapter: LoopbackAdapter) -> None:
        await send("m1", "start")
        await send("m2", "2")
        await send("m3", "Ann")                          # an open question takes any text
        await send("m4", "forget it, tell me a joke")
        await _until(lambda: len(engine.texts) == 2)
        assert engine.answers == [ClarifyAnswer(answers={"q0": "Blue", "q1": "Ann"})]
        assert engine.texts == ["start", "forget it, tell me a joke"]

    _clarifying(tmp_path, steps)


def test_prose_before_any_answer_withdraws_the_clarify(tmp_path: Path) -> None:
    async def steps(send: Any, engine: Clarifying, sent: list[Outbound], adapter: LoopbackAdapter) -> None:
        await send("m1", "start")
        await send("m2", "something else entirely")
        await _until(lambda: len(engine.texts) == 2)
        assert engine.answers[0] == "withdrawn"

    _clarifying(tmp_path, steps)


def test_a_secret_question_is_closed_as_undelivered_in_a_chat(tmp_path: Path) -> None:
    """Harness 36: a chat cannot take a secret, so the question closes at once as undelivered (`main`'s messaging
    surfaces answer the skill with the unsupported hint) and the turn goes on; before, it waited for /stop."""
    class Secretive(Clarifying):
        def question(self, pid: PromptId, turn: TurnId) -> ApprovalPrompt | ClarifyPrompt | SecretPrompt:
            return SecretPrompt(id=pid, turn=turn, name="SUDO_PASSWORD", description="sudo password")

    async def steps(send: Any, engine: Clarifying, sent: list[Outbound], adapter: LoopbackAdapter) -> None:
        shown = await send("m1", "start")
        await _until(lambda: any(out.text == "decided:none" for out in sent))
        assert shown[0].startswith("🔒 This step needs a secret")
        assert engine.answers == ["undelivered"]

    _clarifying(tmp_path, steps, Secretive)


def test_an_approval_card_says_the_configured_time_limit(tmp_path: Path) -> None:
    """Harness 43: the card said "5 minutes" whatever `approvals.timeout` was; it says the configured limit, as `main`
    words it (not the time left when the card is drawn)."""
    class Ninety(Asking):
        def question(self, pid: PromptId, turn: TurnId) -> ApprovalPrompt | ClarifyPrompt:
            return ApprovalPrompt(id=pid, turn=turn, call=None, title="dangerous command", detail="rm -rf /tmp/x",
                                  expires_at=time.time() + 90)

    async def scenario() -> None:
        sent: list[Outbound] = []
        adapter = LoopbackAdapter(bot="bot", fate=lambda _op, out: sent.append(out))
        engine = Ninety(tmp_path)
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                  "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              {"loopback": {"home_channel": "c0"}, "approvals": {"timeout": 90}}, {"loopback": {}},
                              engine=engine,
                              adapters={"loopback": adapter})
        try:
            await _until(lambda: running.runtime.platforms["loopback"].identity is not None)
            adapter.deliver(_inbound("m1", "clean up"))
            await _until(lambda: any(out.buttons for out in sent))
            card = next(out for out in sent if out.buttons)
            assert card.text.endswith("\n\nIf you don't answer within 90 seconds it will NOT run.")
            adapter.deliver(_inbound("m2", "/deny"))
            await _until(lambda: any(out.text == "decided:deny" for out in sent))
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(scenario())
