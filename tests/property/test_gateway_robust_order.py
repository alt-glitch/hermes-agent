"""A send slower than the turn that follows it: per chat, answers are shown in the order their
turns ran, none overtakes an earlier one, none is lost. Over the real gateway runtime
(`hermes.gateway._assemble`, rpc's live registry on a real `state.db`, feeds, write lanes) with the
loopback platform, whose sends are made to take a generated time (`LoopbackAdapter.slow`) on the
loop's clock, which the test moves forward (`SkipLoop`). The scripted agent answers at once.

A user sends messages to two chats, one at a time, each after the previous message's turn has
started (so a slow answer is still being sent while the next turn runs and answers); some of the
messages are `/new` (sent once every turn has ended, so it stops none), which moves the chat to a
new conversation (its own feed) while the old conversation's answer may still be on the wire.

Invariant: in each chat the `echo:` answers appear in the order the turns ran, each exactly once.

Broken variant (`_refs/tmp/gateway-robust/broken/order-*.txt`): each answer shown from its own
task instead of in the feed's order fails it.
"""
from __future__ import annotations

import asyncio
import itertools
import tempfile
import threading
import time
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Sender
from hermes.gateway._assemble import Running, start, stop
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.rpc.host import Ended, Host, Job
from hermes.rpc.types import Message, MessageId, SessionId, TextPart
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


class SkipLoop(asyncio.SelectorEventLoop):
    """An event loop whose clock the test can move forward: timers fire as if time had passed."""

    skipped = 0.0

    def time(self) -> float:
        return super().time() + self.skipped


class Agent:
    """Answers `echo:<text>` at once; remembers the order turns ran in."""

    def __init__(self, home: Path) -> None:
        self.db = open_state(home)
        self.lock = threading.Lock()
        self.ran: list[str] = []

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
        host.begin(Message(id=MessageId(job.request), role="user", parts=(TextPart(text=job.text),), created_at=now),
                   created)
        with self.lock:
            self.ran.append(job.text)
        answer, uid = f"echo:{job.text}", f"a-{job.request}"
        store.append(job.session, MessageRecord(role="assistant", content=answer, timestamp=time.time(), uid=uid))
        host.committed(Message(id=MessageId(uid), role="assistant", parts=(TextPart(text=answer),),
                               created_at=time.time()))
        return Ended("answered")


STEPS = st.lists(st.tuples(st.sampled_from(["a", "b"]), st.sampled_from(["text", "text", "text", "new"]),
                           st.sampled_from([0.0, 0.5, 5.0, 40.0])), min_size=2, max_size=7)


def _idle(running: Running) -> bool:
    runtime = running.runtime
    return all(runtime.app.services.live.running(SessionId(key)) is None for key in runtime.feeds)


async def _until(check, what: str, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, what
        await asyncio.sleep(0.005)


def _run(steps: list[tuple[str, str, float]]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        loop = SkipLoop()
        agent = Agent(root / "home")
        delays: list[float] = []
        adapter = LoopbackAdapter(bot="bot")
        adapter.slow = lambda out: delays.pop(0) if out.text.startswith("echo:") and delays else 0.0
        environ = {"LOOPBACK_ALLOW_ALL_USERS": "true", "HERMES_GATEWAY_LOCK_DIR": str(root / "locks")}
        tree = {"loopback": {"home_channel": "home"}, "approvals": {"destructive_slash_confirm": False},
                "display": {"busy_input_mode": "queue", "busy_ack_enabled": False}}
        ids = itertools.count(1)

        async def scenario() -> None:
            running = await start(Home.at(root / "home"), environ, tree, {"loopback": {}}, engine=agent,
                                  adapters={"loopback": adapter})
            try:
                await _until(lambda: not adapter.down and adapter.connects, "never connected")
                texts: list[str] = []
                for chat, kind, delay in steps:
                    message = str(next(ids))
                    if kind == "new":   # once every turn is over (a running one would be stopped, GD-09)
                        await _until(lambda: _idle(running), "a turn never ended")
                        adapter.deliver(Inbound(ChatRef("loopback", chat, ChatType.DM), Sender(id="u"), message,
                                                "/new", at=0.0))
                        await asyncio.sleep(0.05)
                        continue
                    text = f"{chat}/{message}"
                    texts.append(text)
                    delays.append(delay)
                    adapter.deliver(Inbound(ChatRef("loopback", chat, ChatType.DM), Sender(id="u"), message, text,
                                            at=0.0))
                    await _until(lambda t=text: t in agent.ran, f"{text} never ran")
                for _ in range(40):   # let every slow send land
                    loop.skipped += 10.0
                    await asyncio.sleep(0.02)
                    shown = [m.text for m in adapter.chat.messages.values()]
                    if all(f"echo:{t}" in shown for t in texts):
                        break
                await asyncio.sleep(0.1)
            finally:
                await stop(running)
                running.runtime.app.services.live.join(timeout=5)

        try:
            loop.run_until_complete(scenario())
        finally:
            agent.db.close()
            loop.close()
        for chat in ("a", "b"):
            shown = [m.text.removeprefix("echo:") for m in adapter.chat.messages.values()
                     if m.chat == chat and m.text.startswith("echo:")]
            ran = [t for t in agent.ran if t.startswith(f"{chat}/")]
            assert shown == ran, (chat, ran, shown, steps)


@settings(max_examples=30, deadline=None)
@given(STEPS)
@example([("a", "text", 40.0), ("a", "text", 0.0)])
@example([("a", "text", 40.0), ("a", "new", 0.0), ("a", "text", 0.0)])
# the answer queued behind a slow one in the old conversation, then /new: the new conversation's
# answer must wait for it (found at load 40: it took the chat first)
@example([("a", "text", 0.0), ("a", "text", 5.0), ("a", "text", 0.0), ("a", "new", 0.0), ("a", "text", 0.0)])
def test_answers_keep_their_turns_order_per_chat(steps: list[tuple[str, str, float]]) -> None:
    _run(steps)
