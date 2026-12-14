"""An explicit rejection must survive restart. An already queued request remains accepted."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import pytest
from tests.integration.test_gateway_reactions import Agent, _until

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Sender, texts
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.process.runtime import Runtime
from hermes.gateway.types import ReplyTarget, ids
from hermes.rpc.host import Ended, Host, Job
from hermes.rpc.types import SessionId
from hermes.store.admissions import Intent
from hermes.store.sessions import SessionStore


def message(number: int, text: str = "book the room") -> Inbound:
    chat = ChatRef("loopback", ids.chat_id("c1"), ChatType.DM)
    return Inbound(chat, Sender(ids.user_id("u")), ids.platform_message_id(str(number)), text, 0.0)


@asynccontextmanager
async def gateway(home: Path) -> AsyncGenerator[tuple[Runtime, LoopbackAdapter]]:
    engine = Agent(home)
    adapter = LoopbackAdapter(bot="bot")
    running = await start(Home.at(home), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                        "HERMES_GATEWAY_LOCK_DIR": str(home / "locks")},
                          {"loopback": {"home_channel": "c0"}}, {"loopback": {}}, engine=engine,
                          adapters={"loopback": adapter})
    try:
        await asyncio.wait_for(running.runtime.recovered.wait(), 10)
        await _until(lambda: running.runtime.platforms["loopback"].identity is not None)
        yield running.runtime, adapter
    finally:
        await stop(running)
        running.runtime.app.services.live.join(timeout=5)
        engine.db.close()


@pytest.mark.parametrize("compacting", [True, False], ids=["local-summary", "other-writer"])
def test_rejected_message_cannot_run_after_restart_or_redelivery(tmp_path: Path, compacting: bool) -> None:
    async def scenario() -> None:
        original = message(1)
        async with gateway(tmp_path) as (runtime, adapter):
            route = runtime.router.route(original.chat, original.sender, original.message_id)
            live = runtime.app.services.live
            session = SessionId(route.session)
            async with AsyncExitStack() as stack:
                if compacting:
                    stack.enter_context(live.compacting(session))
                else:
                    assert live.leases is not None
                    held = live.leases.take(session)
                    assert held is not None
                    stack.callback(held.release)
                adapter.deliver(original)
                await _until(lambda: texts.BUSY_ELSEWHERE in adapter.chat.texts("c1"))
                assert runtime.ledger.unsent() == []
                assert not live.ledger.queued()
        async with gateway(tmp_path) as (runtime, adapter):
            live = runtime.app.services.live
            served = runtime.platforms["loopback"]
            await runtime.admit("loopback", served, original)
            assert not runtime.chains
            store = SessionStore(runtime.app.services.state)
            assert not store.messages(session)
            adapter.deliver(message(2))
            await _until(lambda: "ok" in adapter.chat.texts("c1"))
            await asyncio.to_thread(live.join, 5)
            assert adapter.chat.texts("c1") == ["ok"]
            assert [r.content for r in store.messages(session) if r.role == "user"] == [original.text]
            assert not runtime.ledger.unsent()
    asyncio.run(scenario())


def test_already_queued_message_is_not_rejected_during_recovery(tmp_path: Path) -> None:
    async def scenario() -> None:
        incoming = message(2)
        async with gateway(tmp_path) as (runtime, adapter):
            adapter.deliver(message(1, "hello"))
            await _until(lambda: "ok" in adapter.chat.texts("c1"))
            route = runtime.router.route(incoming.chat, incoming.sender, incoming.message_id)
            session = SessionId(route.session)
            request = runtime.ledger.admit("loopback", "bot", incoming, ReplyTarget(incoming.chat), keep=True)
            assert request
            runtime.ledger.bind([request], session, incoming)
            live = runtime.app.services.live
            live.ledger.queue(session, request, Intent.QUEUE, {"text": incoming.text, "attachments": []})
            assert live.leases is not None
            held = live.leases.take(session)
            assert held is not None
        try:
            async with gateway(tmp_path) as (runtime, adapter):
                assert [r.request for r in runtime.app.services.live.ledger.queued()] == [request]
                assert [r[1] for r in runtime.ledger.unsent()] == [request]
                feed = runtime.feed(session)
                await _until(lambda: feed.handled == feed.pushed)
                assert texts.BUSY_ELSEWHERE not in adapter.chat.texts("c1")
        finally:
            held.release()
        async with gateway(tmp_path) as (runtime, adapter):
            await _until(lambda: "ok" in adapter.chat.texts("c1"))
            await asyncio.to_thread(runtime.app.services.live.join, 5)
            assert adapter.chat.texts("c1") == ["ok"]
            assert not runtime.ledger.unsent()
            assert not runtime.app.services.live.ledger.queued()
    asyncio.run(scenario())


def test_queue_command_does_not_confirm_a_rejection_when_the_running_turn_changed(tmp_path: Path) -> None:
    """An active turn can end and a summary take its lease before /queue takes the session lock."""
    async def scenario() -> None:
        incoming = message(1, "/queue book the room")
        async with gateway(tmp_path) as (runtime, adapter):
            route = runtime.router.route(incoming.chat, incoming.sender, incoming.message_id)
            target = ReplyTarget(incoming.chat)
            request = runtime.ledger.admit("loopback", "bot", incoming, target, keep=False)
            assert request
            with runtime.app.services.live.compacting(SessionId(route.session)):
                await runtime.commands._queue(runtime.platforms["loopback"], incoming, target, route, request,
                                              "book the room", running=True)
            feed = runtime.feed(route.session)
            await _until(lambda: feed.handled == feed.pushed)
            assert adapter.chat.texts("c1") == [texts.BUSY_ELSEWHERE]
            assert not runtime.ledger.unsent()
    asyncio.run(scenario())


def test_invalid_stored_route_refuses_the_message_once_and_preserves_the_record(tmp_path: Path) -> None:
    async def scenario() -> None:
        incoming = message(1)
        damaged = "legacy\x00session"
        async with gateway(tmp_path) as (runtime, _adapter):
            router = runtime.router
            route = router.route(incoming.chat, incoming.sender, incoming.message_id)
            row = router.routes.get(router.scope, route.key)
            assert row is not None
            router.routes.put(router.scope, route.key, {**row, "session_id": damaged}, 1)
        for first in (True, False):
            async with gateway(tmp_path) as (runtime, adapter):
                await runtime.receive("loopback", incoming)
                await runtime.drain(3)
                assert runtime.ledger.unsent() == []
                assert not runtime.app.services.live.ledger.queued()
                assert bool(adapter.chat.texts("c1")) == first
                if first:
                    assert "invalid session" in adapter.chat.texts("c1")[0].lower()
                router = runtime.router
                current = router.routes.get(router.scope, route.key)
                assert current is not None and current["session_id"] == damaged

    asyncio.run(scenario())


def test_queued_skill_replays_its_authorized_revision_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    revisions: list[str] = []
    original = Agent.run

    def record(self: Agent, job: Job, host: Host) -> Ended:
        if job.skill:
            revisions.append(job.skill_revision)
        return original(self, job, host)

    monkeypatch.setattr(Agent, "run", record)

    async def scenario() -> None:
        incoming = message(2, "/camp directions")
        digest = "a" * 64
        async with gateway(tmp_path) as (runtime, adapter):
            adapter.deliver(message(1, "hello"))
            await _until(lambda: "ok" in adapter.chat.texts("c1"))
            route = runtime.router.route(incoming.chat, incoming.sender, incoming.message_id)
            request = runtime.ledger.admit("loopback", "bot", incoming, ReplyTarget(incoming.chat), keep=True)
            assert request
            runtime.ledger.bind([request], route.session, incoming, skill=True, skill_revision=digest)
            assert not runtime.ledger.rejected("other-session", request)
            assert not runtime.ledger.rejected(route.session, "other-request")
            assert runtime.ledger.skill_revision(request) == digest
            live = runtime.app.services.live
            live.ledger.queue(route.session, request, Intent.QUEUE, {"text": incoming.text, "attachments": [],
                                                                  "skill": True, "skill_revision": digest})
        async with gateway(tmp_path) as (runtime, adapter):
            await _until(lambda: "ok" in adapter.chat.texts("c1"))
            await asyncio.to_thread(runtime.app.services.live.join, 5)
            assert revisions == [digest]
            assert not runtime.ledger.unsent() and not runtime.ledger.skill_revision(request)
            assert not runtime.app.services.live.ledger.queued()
        async with gateway(tmp_path):
            assert revisions == [digest]

    asyncio.run(scenario())


@pytest.mark.parametrize("queued", [True, False], ids=["in-the-session-queue", "held-by-the-gateway"])
def test_a_queued_retried_skill_keeps_its_first_text_across_a_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                                     queued: bool) -> None:
    """A chat `/retry` of a skill turn queues the text the skill was first sent with; a restart before its turn
    sends exactly that once, whether the session had queued it or only the gateway held it (the skill's inline
    shell is not run again)."""
    seen: list[tuple[str, str | None]] = []
    original = Agent.run

    def record(self: Agent, job: Job, host: Host) -> Ended:
        if job.skill:
            seen.append((job.skill_revision, job.skill_replay))
        return original(self, job, host)

    monkeypatch.setattr(Agent, "run", record)

    async def scenario() -> None:
        incoming = message(2, "/camp directions")
        digest, first = "b" * 64, "/camp directions\n\n[The user invoked the \"camp\" skill.] Run 1."
        async with gateway(tmp_path) as (runtime, adapter):
            adapter.deliver(message(1, "hello"))
            await _until(lambda: "ok" in adapter.chat.texts("c1"))
            route = runtime.router.route(incoming.chat, incoming.sender, incoming.message_id)
            request = runtime.ledger.admit("loopback", "bot", incoming, ReplyTarget(incoming.chat), keep=True)
            assert request
            runtime.ledger.bind([request], route.session, incoming, skill=True, skill_revision=digest,
                                skill_replay=first)
            assert runtime.ledger.skill_replay(request) == first
            if queued:
                runtime.app.services.live.ledger.queue(
                    route.session, request, Intent.QUEUE, {"text": incoming.text, "attachments": [], "skill": True,
                                                           "skill_revision": digest, "skill_replay": first})
        async with gateway(tmp_path) as (runtime, adapter):
            await _until(lambda: "ok" in adapter.chat.texts("c1"))
            await asyncio.to_thread(runtime.app.services.live.join, 5)
            assert seen == [(digest, first)]
            assert not runtime.ledger.unsent() and not runtime.app.services.live.ledger.queued()

    asyncio.run(scenario())


@pytest.mark.parametrize("queued", [True, False])
def test_an_unverified_skill_is_returned_to_its_chat_once_after_restart(tmp_path: Path, queued: bool) -> None:
    async def scenario() -> None:
        incoming = message(2, "/camp directions")
        async with gateway(tmp_path) as (runtime, adapter):
            adapter.deliver(message(1, "hello"))
            await _until(lambda: "ok" in adapter.chat.texts("c1"))
            route = runtime.router.route(incoming.chat, incoming.sender, incoming.message_id)
            request = runtime.ledger.admit("loopback", "bot", incoming, ReplyTarget(incoming.chat), keep=True)
            assert request
            runtime.ledger.bind([request], route.session, incoming, skill=True)
            if queued:
                runtime.app.services.live.ledger.queue(route.session, request, Intent.QUEUE,
                                                       {"text": incoming.text, "attachments": [], "skill": True})
        async with gateway(tmp_path) as (runtime, adapter):
            await _until(lambda: bool(adapter.chat.texts("c1")))
            await asyncio.to_thread(runtime.app.services.live.join, 5)
            responses = adapter.chat.texts("c1")
            assert len(responses) == 1 and "resend" in responses[0].lower()
            assert not runtime.ledger.unsent() and not runtime.app.services.live.ledger.queued()
            adapter.deliver(message(3, "hello again"))
            await _until(lambda: "ok" in adapter.chat.texts("c1"))
            assert adapter.chat.texts("c1") == [responses[0], "ok"]
        async with gateway(tmp_path) as (runtime, adapter):
            await asyncio.to_thread(runtime.app.services.live.join, 5)
            assert not adapter.chat.texts("c1")

    asyncio.run(scenario())
