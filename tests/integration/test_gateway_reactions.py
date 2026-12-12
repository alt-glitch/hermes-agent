"""The reactions `main` showed on the message a turn answers (`gateway/platforms/base.py`
`on_processing_start`/`on_processing_complete`): 👀 while it runs, then ✅ when answered or ❌ when
the turn failed; a stopped turn's reaction is cleared. Only where the adapter shows reactions
(`caps.reactions`) and `<PREFIX>_REACTIONS` is not off.

The real runtime (`_assemble.start`) with the loopback adapter and a scripted agent that answers,
or fails when the text says so.
"""

import asyncio
import time
from pathlib import Path
from typing import Any

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Sender
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import start, stop
from hermes.gateway.types import PlatformMessageId
from hermes.rpc.host import Ended, Host, Job
from hermes.rpc.types import Message, MessageId, TextPart
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


class Agent:
    def __init__(self, home: Path) -> None:
        self.db = open_state(home)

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
        if job.text == "fail":
            return Ended("failed", "boom")
        uid = f"a-{job.request}"
        store.append(job.session, MessageRecord(role="assistant", content="ok", timestamp=time.time(), uid=uid))
        host.committed(Message(id=MessageId(uid), role="assistant", parts=(TextPart(text="ok"),),
                               created_at=time.time()))
        return Ended("answered")


async def _until(check: Any, timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.02)


def _run(tmp_path: Path, environ: dict[str, str], texts: list[str], *, reactions: bool = True) -> list[Any]:
    async def scenario() -> list[Any]:
        release = asyncio.Event()

        class SlowChat(LoopbackAdapter):
            async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
                if emoji == "👀":
                    await release.wait()
                await super().react(chat, message_id, emoji)

        adapter = SlowChat(bot="bot", reactions=reactions)
        engine = Agent(tmp_path)
        running = await start(Home.at(tmp_path), {"LOOPBACK_ALLOW_ALL_USERS": "true",
                                                  "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), **environ},
                              {"loopback": {"home_channel": "c0"}}, {"loopback": {}}, engine=engine,
                              adapters={"loopback": adapter})
        try:
            await _until(lambda: running.runtime.platforms["loopback"].identity is not None)
            for n, text in enumerate(texts):
                release.clear()
                shown = len(adapter.chat.texts("c1"))
                adapter.deliver(Inbound(chat=ChatRef("loopback", "c1", ChatType.DM), sender=Sender(id="u"),
                                        message_id=f"m{n}", text=text, at=0.0))
                await _until(lambda shown=shown: len(adapter.chat.texts("c1")) > shown)   # its reply or failure
                # A late "working" update must never overwrite the final reaction.
                release.set()
                if reactions and environ.get("LOOPBACK_REACTIONS") != "false":
                    await _until(lambda n=n: len(adapter.chat.reactions) >= (n + 1) * 2)
            return list(adapter.chat.reactions)
        finally:
            await stop(running)
            running.runtime.app.services.live.join(timeout=5)
            engine.db.close()

    return asyncio.run(scenario())


def test_eyes_then_a_check_or_a_cross(tmp_path: Path) -> None:
    assert _run(tmp_path, {}, ["hello", "fail"]) == [("m0", "👀"), ("m0", "✅"), ("m1", "👀"), ("m1", "❌")]


def test_no_reactions_when_turned_off_or_not_shown(tmp_path: Path) -> None:
    assert _run(tmp_path / "off", {"LOOPBACK_REACTIONS": "false"}, ["hello"]) == []
    assert _run(tmp_path / "caps", {}, ["hello"], reactions=False) == []
