"""Chat commands control only an adapter waiting for a reconnect in the same profile."""

import asyncio
from pathlib import Path

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Sender
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.process.supervisor import Link, LinkState, PlatformState


def test_manual_pause_survives_the_retry_deadline_and_resume_runs_once(tmp_path: Path) -> None:
    async def scenario() -> None:
        chat, unavailable = LoopbackAdapter(), LoopbackAdapter()
        unavailable.connect_failures = 2
        history: list[PlatformState] = []

        def report(name: str, state: PlatformState) -> None:
            if name == "telegram":
                history.append(state)

        config = {"telegram": {"enabled": True}, "loopback": {"allow_admin_from": ["u"]}}
        runtime_env = {"LOOPBACK_ALLOW_ALL_USERS": "true", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
        running = await start(Home.at(tmp_path), runtime_env, config, config, report=report,
                              adapters={"loopback": chat, "telegram": unavailable})

        async def ask(command: str, *, sender: str = "u") -> str:
            before = len(chat.chat.messages)
            chat.deliver(Inbound(chat=ChatRef("loopback", "admin", ChatType.DM), sender=Sender(id=sender),
                                 message_id=str(before + 1), text=command, at=0.0))
            async with asyncio.timeout(5):
                while len(chat.chat.messages) == before:
                    await asyncio.sleep(0.01)
            return chat.chat.texts("admin")[-1]

        try:
            async with asyncio.timeout(5):
                while not unavailable.connects:
                    await asyncio.sleep(0.01)
            assert "is now `/platforms`" in await ask("/platform pause telegram", sender="guest")
            assert "admin-only" in await ask("/platforms pause telegram", sender="guest")
            assert "telegram — retrying (attempt 1)" in await ask("/platforms")
            assert "telegram paused" in await ask("/platforms pause TELEGRAM")
            assert history[-1].state is LinkState.PAUSED
            assert "already paused" in await ask("/platforms pause telegram")
            assert "not in the retry queue" in await ask("/platforms pause loopback")
            assert "Unknown platform" in await ask("/platforms resume unavailable")
            await asyncio.sleep(1.2)  # longer than the first retry including maximum jitter
            assert len(unavailable.connects) == 1
            status = await ask("/platforms list")
            assert "Connected: loopback" in status and "telegram — PAUSED" in status
            assert "telegram resumed" in await ask("/platforms resume telegram")
            async with asyncio.timeout(2):
                while len(unavailable.connects) < 2:
                    await asyncio.sleep(0.01)
            assert "retrying (attempt 1)" in await ask("/platforms")
            assert "already retrying" in await ask("/platforms resume telegram")
            link = running.runtime.platforms["telegram"].link
            assert await link.wait_up(3)
            assert "Connected: loopback, telegram" in await ask("/platforms")
            assert len(unavailable.connects) == 3
            assert "not in the retry queue" in await ask("/platforms pause telegram")
            unavailable.connect_failures = 1
            unavailable.drop()
            async with asyncio.timeout(3):
                while link.state is not LinkState.RETRYING:
                    await asyncio.sleep(0.01)
            assert "telegram paused" in await ask("/platforms pause telegram")
        finally:
            async with asyncio.timeout(5):
                await stop(running)

    asyncio.run(scenario())


def test_a_shared_relay_cannot_be_stopped_by_one_of_its_bots() -> None:
    relay = Link(shared=True)
    relay.change(LinkState.RETRYING)
    assert not relay.pause("pause one bot")
    assert relay.state is LinkState.RETRYING
