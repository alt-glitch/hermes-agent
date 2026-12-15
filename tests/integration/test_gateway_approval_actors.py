"""Shared chats. Answer authority follows the original prompt through buttons, slash and plain text."""

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_gateway_approvals import Asking, _inbound, _until

from hermes.core.home import Home
from hermes.gateway import ChatType, Outbound, Sender
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.types import ChatId, UserId
from hermes.rpc.types import ApprovalPrompt, ClarifyAnswer, ClarifyPrompt, ClarifyQuestion, PromptId, TurnId


@pytest.mark.parametrize("case", [
    "button", "text", "slash", "clarify", "confirm", "confirm_command", "gated", "list_only",
    "deny_only", "independent", "admin", "wildcard", "ordinary",
])
def test_only_an_authorized_actor_can_use_the_pending_card(tmp_path: Path, case: str) -> None:
    class Review(Asking):
        def question(self, pid: PromptId, turn: TurnId) -> ApprovalPrompt | ClarifyPrompt:
            if case == "clarify":
                return ClarifyPrompt(id=pid, turn=turn, questions=(ClarifyQuestion(id="q", question="Which color?"),))
            return ApprovalPrompt(id=pid, turn=turn, call=None, title="Review", detail="Proposed change")

    async def scenario() -> None:
        sent: list[Outbound] = []
        adapter = LoopbackAdapter(bot="bot", fate=lambda _op, out: sent.append(out))
        engine = Review(tmp_path)
        extra: dict[str, Any] = {"home_channel": "c0"}
        approvals: dict[str, Any] = {"approvers": []}
        if case in ("gated", "deny_only", "confirm_command", "wildcard", "admin"):
            extra.update(group_allow_admin_from=["admin"], group_user_allowed_commands=["deny"])
            approvals["approvers"] = ["*"] if case != "admin" else []
        if case in ("independent", "list_only", "admin", "wildcard"):
            approvals["approvers_only"] = True
            if case != "wildcard":
                approvals["approvers"] = ["reviewer"]
        if case == "ordinary":
            approvals = {}
        tree = {"loopback": extra, "approvals": approvals, "group_sessions_per_user": False}
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                   "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              tree, tree, engine=engine, adapters={"loopback": adapter})

        async def send(index: str, actor: str, text: str) -> Outbound:
            sent.clear()
            raw = _inbound(index, text)
            sender = Sender(id=UserId(actor), id_alt=UserId("admin") if actor == "alias" else None)
            adapter.deliver(replace(raw, sender=sender, chat=replace(raw.chat, chat_type=ChatType.GROUP)))
            await _until(lambda: bool(sent))
            return sent[0]

        try:
            await _until(lambda: running.runtime.platforms["loopback"].identity is not None)
            opener = "admin" if case == "confirm_command" else "requester"
            if case in ("confirm", "confirm_command"):
                card = await send("start", opener, "/new")
                # Even if a stale route still points at this session, a different chat
                # cannot act on the card.
                origin = card.target.chat
                stranger = replace(_inbound("other", ""), chat=replace(origin, chat_id=ChatId("other")))
                platform = running.runtime.platforms["loopback"]
                assert not running.runtime.same_chat(platform, origin, stranger)
                result = await send("foreign", "guest", card.buttons[0][1].data)
                assert "Only " in result.text or "/new is admin-only" in result.text
                assert not (tmp_path / "config.yaml").exists()
                assert "cancelled" in (await send("own", opener, card.buttons[1][0].data)).text
                assert not running.runtime.ledger.unsent()
                return
            card = await send("start", opener, "request")
            button = card.buttons[0][0].data if case != "clarify" else ""
            if case != "ordinary":
                actor = "requester" if case in ("independent", "list_only", "wildcard") else "guest"
                attempted = {"text": "yes", "slash": "/approve always", "clarify": "wrong",
                             "list_only": "/approve", "gated": "session"}.get(case, button)
                refused = await send("foreign", actor, attempted)
                assert not engine.answers, "The attempted answer dismissed another person's card"
                assert "Only " in refused.text or "/approve is admin-only" in refused.text
            actor = {"admin": "alias", "gated": "admin", "independent": "reviewer", "list_only": "reviewer",
                     "wildcard": "guest", "deny_only": "guest", "ordinary": "guest"}.get(case, "requester")
            choice = {"clarify": "blue", "list_only": "/approve", "wildcard": "no", "deny_only": "/deny",
                      "text": "yes"}.get(case, button)
            await send("verified", actor, choice)
            await _until(lambda: len(engine.answers) == 1)
            if case == "clarify":
                assert engine.answers == [ClarifyAnswer(answers={"q": "blue"})]
            else:
                assert engine.answers[0].decision == ("deny" if case in ("wildcard", "deny_only") else "once")
            assert not running.runtime.ledger.unsent()
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["redirect", "steer"])
@pytest.mark.parametrize("second", ["requester", "different", "missing"])
def test_joined_input_preserves_the_requester_only_for_one_author(
        tmp_path: Path, mode: str, second: str) -> None:
    import threading

    from hermes.rpc.host import Ended, Host, Job

    ready = threading.Event()
    proceed = threading.Event()

    class Merged(Asking):
        def run(self, job: Job, host: Host) -> Ended:
            self.host = host
            job.redirect.set(lambda _text, _request: True)
            return super().run(job, host)

        def question(self, pid: PromptId, turn: TurnId) -> ApprovalPrompt | ClarifyPrompt:
            ready.set()
            assert proceed.wait(10)
            if mode == "steer":
                update = self.host.take_steer()
                assert update
                self.host.steer_landed(update.request)
            return ApprovalPrompt(id=pid, turn=turn, call=None, title="Review", detail="Proposed change")

    async def scenario() -> None:
        sent: list[Outbound] = []
        adapter = LoopbackAdapter(bot="bot", fate=lambda _op, out: sent.append(out))
        engine = Merged(tmp_path)
        tree = {"loopback": {"home_channel": "c0"}, "approvals": {"approvers": ["reviewer"]},
                "group_sessions_per_user": False}
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                   "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")},
                              tree, tree, engine=engine, adapters={"loopback": adapter})

        def send(index: str, actor: str, text: str) -> None:
            raw = _inbound(index, text)
            chat = replace(raw.chat, chat_type=ChatType.GROUP)
            adapter.deliver(replace(raw, sender=Sender(id=UserId(actor)), chat=chat))

        try:
            await _until(lambda: running.runtime.platforms["loopback"].identity is not None)
            send("start", "requester", "request")
            await _until(ready.is_set)
            send("next", second, "/steer more" if mode == "steer" else "more")
            await _until(lambda: bool(sent))
            if second == "missing":
                kept = running.runtime.ledger.unsent()
                assert len(kept) == 1
                _, request, session, _, _ = kept[0]
                assert session
                running.runtime.ledger.bind([request], session, None)
            proceed.set()
            await _until(lambda: any(out.buttons for out in sent))
            card = next(out for out in sent if out.buttons)
            sent.clear()
            send("first-press", "requester", card.buttons[0][0].data)
            await _until(lambda: bool(sent))
            if second != "requester":
                assert not engine.answers
                assert "Only an admin or a listed approver" in sent[0].text
                send("review", "reviewer", "/approve")
            await _until(lambda: len(engine.answers) == 1)
            assert engine.answers[0].decision == "once"
        finally:
            proceed.set()
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(scenario())
