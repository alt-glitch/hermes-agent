"""Only a delivered reminder to the profile's home channel postpones the next question."""

import asyncio
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from tests.integration.test_gateway_reactions import Agent

from hermes.core.config import retention
from hermes.core.home import Home
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process import maintenance
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.types import ChatRef, ChatType, Inbound, Outbound, Outcome, Sender, ids
from hermes.store import prune_advisor


def test_only_a_delivered_home_notice_snoozes_and_only_an_admin_can_answer(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = tmp_path / "profiles" / "scout"
    profile.mkdir(parents=True)
    env = {"LOOPBACK_ALLOW_ALL_USERS": "true", "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
    platform = {"loopback": {"home_channel": "admin", "allow_admin_from": ["owner"]}}
    monkeypatch.setattr(prune_advisor, "disk", lambda _: prune_advisor.Disk(1000, 1, 999))

    async def scenario() -> None:
        posts: list[Outbound] = []
        responses: asyncio.Queue[str] = asyncio.Queue()
        outcome = Outcome.REFUSED

        def collect(_op: str, out: Outbound) -> Outcome | None:
            if out.target.chat.chat_id == "admin":
                posts.append(out)
                return outcome
            responses.put_nowait(out.text)
            return None

        adapter = LoopbackAdapter(fate=collect)
        adapter.caps = replace(adapter.caps, command_prefix="!")
        engine = Agent(profile)
        running = await start(Home.at(profile), env, platform, platform, engine=engine, adapters={"loopback": adapter})
        rt = running.runtime

        async def answer(sender: str) -> str:
            adapter.deliver(Inbound(ChatRef("loopback", ids.chat_id("42"), ChatType.DM),
                                    Sender(ids.user_id(sender)), ids.platform_message_id(sender), "!autoprune on", 0))
            return await asyncio.wait_for(responses.get(), 8)

        try:
            assert "admin-only" in await answer("outsider")
            assert retention.choice(profile, env).origin is retention.Origin.DEFAULT
            launch = AsyncMock()
            launch.return_value.wait.return_value = 0
            monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
            owner = rt.app.services.profile_owner
            rt.app.services.profile_owner = replace(owner, identity=None)
            await maintenance.tick(rt, env)
            await maintenance.ask(rt, env)
            assert not posts
            launch.assert_not_awaited()
            rt.app.services.profile_owner = owner
            await maintenance.tick(rt, env)
            launch.assert_awaited_once()
            assert launch.await_args and launch.await_args.kwargs["env"]["HERMES_HOME"] == str(profile)
            await maintenance.ask(rt, env)
            assert posts and all("!autoprune on" in post.text for post in posts)
            assert not retention.snoozed(profile, time.time())
            posts.clear()
            outcome = Outcome.UNKNOWN
            await maintenance.ask(rt, env)
            assert not retention.snoozed(profile, time.time())
            assert posts
            posts.clear()
            outcome = Outcome.OK
            await maintenance.ask(rt, env)
            assert retention.snoozed(profile, time.time()) and not retention.snoozed(tmp_path, time.time())
            await maintenance.ask(rt, env)
            assert len(posts) == 1
            assert "admin-only" in await answer("guest")
            assert retention.choice(profile, env).origin is retention.Origin.DEFAULT
            assert "Auto-prune is on" in await answer("owner")
            assert retention.choice(profile, env).enabled
            assert not retention.choice(tmp_path, env).enabled
            await maintenance.ask(rt, env)
            assert len(posts) == 1
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    asyncio.run(scenario())
