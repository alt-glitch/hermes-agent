"""GD-04/GD-11 (a platform message id acts once, across redeliveries, adapter replacement and
restarts), GD-10 (a redelivered control command acts once), GD-08 (follow-ups processed once, in
order), GD-09 (no output of a stopped turn after "Stopped"), GD-06 at the chat (each answer shown
once), GD-16 (nothing crosses profiles), over the real gateway runtime (`hermes.gateway.process.assembly`):
the durable ledger, the router, `hermes.rpc`'s live registry on a real `state.db`, the feeds, and
the loopback adapter. Only the agent is scripted: each turn stores its user row, then parks at a
gate the test opens; an opened turn answers `echo:<text>`. Two profiles run side by side in one
loop, each with its own home.

Rules: a chat sends a new message; a chat sends two or three messages in a row (a burst, nothing
waited for between them); the platform redelivers one it sent before; a chat sends /stop;
a parked turn finishes; a profile's process restarts (a new runtime and a new adapter over the same
home), after which the platform replays every message it ever sent (Telegram keeps undelivered
updates; a webhook retries). The busy mode is drawn per run (queue, steer, interrupt, and interrupt
with an agent that takes the message into the running turn, `main`'s redirect).

Invariants: no message id starts a second turn; a `/stop` answers at most once, also when the
platform replays it after a restart; within a chat turns start in arrival order; a
session only ever sees one chat's messages and a profile only its own chats; nothing a stopped turn
stores after its stop (the scripted agent stores `partial:<text>`, as the real one stores what it
had streamed) reaches the chat; an answer is shown at most once and only for a turn that answered;
at rest every message sent has run exactly once and every answer given while its process was up is
shown exactly once. A `/stop` holds what its chat queued (the operator's item 33): a message waiting behind the
running turn when `/stop` lands never starts while the run goes on (invariant), and runs once the chat sends `/queue`,
which the teardown sends to every chat before it checks "at rest". Queued messages merge as `main` merges them:
in queue mode the messages of a burst that arrive while the chat's turn runs become one turn (their texts joined
by newlines, in order); in steer and interrupt modes, and outside a burst, every message is its own turn.

Baseline counterexample (`formal/gateway_delivery/README.md`, GD-04): in `main` a redelivery after
an adapter reconnect, while the turn runs, joins the running admission as a second waiter and the
answer is posted twice. Here: `send`, `restart` (replay of the running message), `release`; the
`@example`-equivalent schedule is `test_redelivery_while_running_answers_once`.
"""

import asyncio
import contextlib
import itertools
import tempfile
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Sender
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import Running, start, stop
from hermes.rpc.host import Ended, Host, Job
from hermes.rpc.types import Message, MessageId, TextPart
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

PROFILES = ("p0", "p1")
CHATS = ("a", "b")


class Agent:
    """The scripted engine of one profile; its record survives restarts (the world's memory).
    With *redirects*, a message sent in interrupt mode joins the running turn (`main`'s redirect):
    the turn answers every message it took."""

    def __init__(self, home: Path, record: World, *, redirects: bool = False) -> None:
        self.db = open_state(home)
        self.world = record
        self.redirects = redirects

    def run(self, job: Job, host: Host) -> Ended:
        world = self.world
        with world.lock:
            world.started.append((job.session, job.text))
            world.starts[job.text] += 1
            gate = world.gates.setdefault(job.text, threading.Event())
            world.in_body += 1
        taken: list[str] = [job.text]
        if self.redirects:
            def redirect(text: str, _uid: str) -> bool:
                with world.lock:
                    if job.cancel.is_set or job.text not in world.waiting:
                        return False
                    world.started.append((job.session, text))
                    world.starts[text] += 1
                    taken.append(text)
                    return True

            job.redirect.set(redirect)
        try:
            store = SessionStore(self.db)
            now = time.time()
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
            with world.lock:
                world.waiting.add(job.text)
            while not gate.wait(0.005):
                if job.cancel.is_set:
                    # As the real agent may: what it had streamed is stored after the stop.
                    uid = f"p-{job.request}"
                    partial = f"partial:{job.text}"
                    store.append(job.session, MessageRecord(role="assistant", content=partial, timestamp=time.time(),
                                                            uid=uid))
                    host.committed(Message(id=MessageId(uid), role="assistant", parts=(TextPart(text=partial),),
                                           created_at=time.time()))
                    return Ended("interrupted")
            with world.lock:
                world.waiting.discard(job.text)
                answered = "\n".join(taken)
            answer = f"echo:{answered}"
            uid = f"a-{job.request}"
            store.append(job.session, MessageRecord(role="assistant", content=answer, timestamp=time.time(), uid=uid))
            host.committed(Message(id=MessageId(uid), role="assistant", parts=(TextPart(text=answer),),
                                   created_at=time.time()))
            with world.lock:
                world.answered.add(answered)
            return Ended("answered")
        finally:
            with world.lock:
                world.in_body -= 1
                world.waiting.discard(job.text)

    def close(self) -> None:
        self.db.close()


class World:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.started: list[tuple[str, str]] = []
        self.starts: Counter[str] = Counter()
        self.gates: dict[str, threading.Event] = {}
        self.waiting: set[str] = set()
        self.answered: set[str] = set()
        self.in_body = 0


class Profile:
    def __init__(self, name: str, root: Path, mode: str) -> None:
        self.redirects = mode == "redirect"
        mode = "interrupt" if mode == "redirect" else mode
        self.name = name
        self.path = root / name
        self.path.mkdir()
        self.home = Home.at(self.path)
        self.world = World()
        self.environ = {"LOOPBACK_ALLOW_ALL_USERS": "true", "HERMES_GATEWAY_LOCK_DIR": str(root / "locks")}
        self.tree = {"loopback": {"home_channel": "home"},
                     "display": {"busy_input_mode": mode, "busy_ack_enabled": False}}
        self.adapters: list[LoopbackAdapter] = []
        self.running: Running | None = None
        self.agent: Agent | None = None
        self.settled_answers: set[str] = set()

    async def boot(self) -> None:
        self.agent = Agent(self.path, self.world, redirects=self.redirects)
        adapter = LoopbackAdapter(bot="bot")
        self.adapters.append(adapter)
        self.running = await start(self.home, self.environ, self.tree, {"loopback": {}}, engine=self.agent,
                                   adapters={"loopback": adapter})

    async def down(self) -> None:
        assert self.running is not None and self.agent is not None
        await stop(self.running)
        self.running.runtime.app.services.live.join(timeout=5)
        self.agent.close()

    @property
    def adapter(self) -> LoopbackAdapter:
        return self.adapters[-1]

    def shown(self) -> list[str]:
        return [shown.text for adapter in self.adapters for shown in adapter.chat.messages.values()]

    async def quiet(self, *, holding: bool = False) -> None:
        """Until every turn the registry started is parked at its gate, and every event and write
        has been handled (*holding*: a burst may still be held)."""
        deadline = time.monotonic() + 15
        stable = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(0.004)
            runtime = self.running.runtime if self.running else None
            busy = runtime is not None and (
                not self.adapter.idle or bool(runtime.chains)
                or any(not f.queue.empty() for f in runtime.feeds.values()))
            claims = [] if runtime is None else [runtime.app.services.live.session(key).claim for key in runtime.feeds]
            with self.world.lock:
                parked = self.world.in_body == len(self.world.waiting) and all(
                    claim is None or claim.job.text in self.world.waiting for claim in claims)
            busy = busy or (not holding and runtime is not None and runtime.bursts.held)
            stable = stable + 1 if parked and not busy else 0
            if stable >= 4:
                return
        raise AssertionError(f"{self.name} never settled")


def parts(turn_text: str) -> list[str]:
    """The messages one turn ran: a merged turn joins them with newlines."""
    return turn_text.split("\n")


def _inbound(profile: str, chat: str, message: str, text: str) -> Inbound:
    return Inbound(chat=ChatRef("loopback", f"{profile}-{chat}", ChatType.DM), sender=Sender(id="u"),
                   message_id=message, text=text, at=0.0)


class GatewaySessions(RuleBasedStateMachine):
    @initialize(mode=st.sampled_from(["queue", "steer", "interrupt", "redirect"]))
    def boot(self, mode: str) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.loop = asyncio.new_event_loop()
        self.ids = itertools.count(1)
        self.profiles = {name: Profile(name, Path(self.dir.name), mode) for name in PROFILES}
        self.sent: dict[str, list[tuple[str, str, str]]] = defaultdict(list)   # profile -> (chat, id, text)
        self.stops: dict[str, list[tuple[str, str]]] = defaultdict(list)       # profile -> (chat, id)
        self.held: dict[str, set[str]] = defaultdict(set)   # profile -> messages a /stop held (until teardown)
        self.mode = mode
        self.bursts: list[tuple[str, bool, bool, list[str]]] = []   # (profile, chat busy, crashed, texts)
        for profile in self.profiles.values():
            self.loop.run_until_complete(profile.boot())

    def _deliver(self, profile: Profile, inbound: Inbound) -> None:
        profile.adapter.deliver(inbound)
        self.loop.run_until_complete(profile.quiet())

    @rule(profile=st.sampled_from(PROFILES), chat=st.sampled_from(CHATS))
    def send(self, profile: str, chat: str) -> None:
        message = str(next(self.ids))
        text = f"{profile}/{chat}/{message}"
        self.sent[profile].append((chat, message, text))
        self._deliver(self.profiles[profile], _inbound(profile, chat, message, text))

    @rule(profile=st.sampled_from(PROFILES), chat=st.sampled_from(CHATS), size=st.integers(2, 3),
          crash=st.booleans())
    def burst(self, profile: str, chat: str, size: int, crash: bool) -> None:
        """*crash*: the process stops while it still holds the burst (it is in the ledger only)."""
        target = self.profiles[profile]
        with target.world.lock:
            busy = any(text.split("/")[1] == chat for text in target.world.waiting)
        texts = []
        for _ in range(size):
            message = str(next(self.ids))
            text = f"{profile}/{chat}/{message}"
            self.sent[profile].append((chat, message, text))
            texts.append(text)
            target.adapter.deliver(_inbound(profile, chat, message, text))
        self.bursts.append((profile, busy, crash, texts))
        if crash:
            self.loop.run_until_complete(target.quiet(holding=True))
            self.restart(profile)
        else:
            self.loop.run_until_complete(target.quiet())

    @precondition(lambda self: any(self.sent.values()))
    @rule(data=st.data())
    def redeliver(self, data: st.DataObject) -> None:
        profile = data.draw(st.sampled_from([p for p in PROFILES if self.sent[p]]))
        chat, message, text = data.draw(st.sampled_from(self.sent[profile]))
        self._deliver(self.profiles[profile], _inbound(profile, chat, message, text))

    @rule(profile=st.sampled_from(PROFILES), chat=st.sampled_from(CHATS))
    def stop_chat(self, profile: str, chat: str) -> None:
        message = str(next(self.ids))
        self.stops[profile].append((chat, message))
        target = self.profiles[profile]
        assert target.running is not None
        live = target.running.runtime.app.services.live
        self._settle_stopping(target)
        # What waits in this chat's conversation behind a running turn (parked at its gate, so nothing starts
        # before the stop lands) is what the stop must hold.
        waiting = {part for key in list(target.running.runtime.feeds) if live.running(key) is not None
                   for item in live.queued(key) for part in parts(item.text) if part.split("/")[1] == chat}
        self._deliver(target, _inbound(profile, chat, message, "/stop"))
        self.held[profile].update(waiting)

    def _settle_stopping(self, profile: Profile) -> None:
        """Until no turn of *profile* is on its way out. In interrupt and redirect mode a message that arrives while
        a turn runs stops that turn and runs next on its own: a snapshot taken while the stopped turn is still
        leaving its gate counted that message as queued, it started before the /stop landed, and the held-message
        invariant failed on a correct run (seeds 1 and 6, 2026-12-19)."""
        assert profile.running is not None
        runtime = profile.running.runtime
        live = runtime.app.services.live

        def stopping() -> bool:
            return any((claim := live.session(key).claim) is not None and claim.job.cancel.is_set
                       for key in list(runtime.feeds))

        deadline = time.monotonic() + 15
        while stopping():
            assert time.monotonic() < deadline, f"{profile.name}: a stopped turn did not end"
            self.loop.run_until_complete(profile.quiet())

    @rule(profile=st.sampled_from(PROFILES))
    def release(self, profile: str) -> None:
        world = self.profiles[profile].world
        with world.lock:
            waiting = sorted(world.waiting, key=lambda t: int(t.rsplit("/", 1)[1]))
        if waiting:
            world.gates[waiting[0]].set()
            self.loop.run_until_complete(self.profiles[profile].quiet())
        self._settle_answers(self.profiles[profile])

    @rule(profile=st.sampled_from(PROFILES))
    def restart(self, profile: str) -> None:
        target = self.profiles[profile]
        self._settle_answers(target)
        self.loop.run_until_complete(target.down())
        self.loop.run_until_complete(target.boot())
        self.loop.run_until_complete(target.quiet())
        for chat, message, text in self.sent[profile]:  # the platform replays what it ever sent
            self._deliver(target, _inbound(profile, chat, message, text))
        for chat, message in self.stops[profile]:  # control commands too (GD-10)
            self._deliver(target, _inbound(profile, chat, message, "/stop"))

    def _settle_answers(self, profile: Profile) -> None:
        with profile.world.lock:
            profile.settled_answers |= profile.world.answered

    @invariant()
    def a_message_runs_at_most_once(self) -> None:
        for profile in self.profiles.values():
            ran = Counter(part for text in profile.world.starts.elements() for part in parts(text))
            assert all(count <= 1 for count in ran.values()), ran

    @invariant()
    def chats_run_in_arrival_order(self) -> None:
        for profile in self.profiles.values():
            by_chat: dict[str, list[int]] = defaultdict(list)
            for _session, text in profile.world.started:
                for part in parts(text):
                    _p, chat, message = part.split("/")
                    by_chat[chat].append(int(message))
            for order in by_chat.values():
                assert order == sorted(order), order

    @invariant()
    def nothing_crosses_sessions_or_profiles(self) -> None:
        for name, profile in self.profiles.items():
            chats_of: dict[str, set[str]] = defaultdict(set)
            for session, text in profile.world.started:
                for part in parts(text):
                    owner, chat, _message = part.split("/")
                    assert owner == name
                    chats_of[session].add(chat)
            assert all(len(chats) == 1 for chats in chats_of.values()), chats_of

    @invariant()
    def a_command_acts_once(self) -> None:
        for name, profile in self.profiles.items():
            answers = [t for t in profile.shown() if t.startswith(("⚡ Stopped", "No active task to stop"))]
            assert len(answers) <= len(self.stops[name]), answers

    @invariant()
    def a_held_message_waits_for_queue(self) -> None:
        for name, profile in self.profiles.items():
            started = {part for _session, text in profile.world.started for part in parts(text)}
            assert not started & self.held[name], (started & self.held[name])

    @invariant()
    def nothing_of_a_stopped_turn_reaches_the_chat(self) -> None:
        for profile in self.profiles.values():
            assert not [text for text in profile.shown() if text.startswith("partial:")]

    @invariant()
    def answers_shown_at_most_once_and_only_when_given(self) -> None:
        for profile in self.profiles.values():
            shown = Counter(text.removeprefix("echo:") for text in profile.shown() if text.startswith("echo:"))
            assert all(count == 1 for count in shown.values()), shown
            assert set(shown) <= profile.world.answered

    def teardown(self) -> None:
        if not hasattr(self, "loop"):
            return
        try:
            for name, profile in self.profiles.items():
                for chat in CHATS:   # run what a /stop held (the chat's own release word)
                    self._deliver(profile, _inbound(name, chat, str(next(self.ids)), "/queue"))
                self._drain(profile)
            for name, profile in self.profiles.items():
                ran = Counter(part for _session, text in profile.world.started for part in parts(text))
                assert {text for _chat, _id, text in self.sent[name]} == set(ran), (self.sent[name], ran)
                shown = {t.removeprefix("echo:") for t in profile.shown() if t.startswith("echo:")}
                assert profile.settled_answers <= shown | self._lost_at_restart(profile)
            self._bursts_merged_as_main_merges()
        finally:
            for profile in self.profiles.values():
                with contextlib.suppress(Exception):
                    self.loop.run_until_complete(profile.down())
            self.loop.close()
            self.dir.cleanup()

    def _bursts_merged_as_main_merges(self) -> None:
        for name, profile in self.profiles.items():
            turn_of = {part: text for _session, text in profile.world.started for part in parts(text)}
            merged = [text for _session, text in profile.world.started if len(parts(text)) > 1]
            if self.mode != "queue":
                assert not merged, merged
                continue
            for owner, busy, crashed, texts in self.bursts:
                if owner != name or crashed:   # a burst cut by a restart is sent message by message
                    continue
                turns = {turn_of[text] for text in texts}
                # Idle, the first message starts a turn at once and the rest join while it runs.
                assert len(turns) == (1 if busy else len(turns)) and len(turns) <= 2, (busy, turns)

    def _drain(self, profile: Profile) -> None:
        sent = {text for _chat, _id, text in self.sent[profile.name]}
        deadline = time.monotonic() + 30
        for _ in range(700):
            with profile.world.lock:
                waiting = list(profile.world.waiting)
                started = {part for _session, text in profile.world.started for part in parts(text)}
            if not waiting:
                # `quiet` cannot see a resend still on its way to the registry (a restart's replay runs
                # on a thread): under load it may not have started yet, so wait for it, not past it
                if sent <= started or time.monotonic() > deadline:
                    break
                self.loop.run_until_complete(asyncio.sleep(0.05))
                continue
            for text in waiting:
                profile.world.gates[text].set()
            self.loop.run_until_complete(profile.quiet())
        self._settle_answers(profile)

    def _lost_at_restart(self, profile: Profile) -> set[str]:
        return set()


TestGatewaySessions = GatewaySessions.TestCase
TestGatewaySessions.settings = settings(max_examples=25, stateful_step_count=14, deadline=None)


def test_redelivery_while_running_answers_once() -> None:
    """The GD-04 schedule: a message's turn is running when the process restarts; the platform
    replays it; the turn is not run again and its answer is shown at most once."""
    machine = GatewaySessions()
    machine.boot(mode="queue")
    machine.send(profile="p0", chat="a")
    machine.restart(profile="p0")
    machine.release(profile="p0")
    machine.a_message_runs_at_most_once()
    machine.answers_shown_at_most_once_and_only_when_given()
    machine.teardown()


def test_a_turn_stopped_before_it_began_shows_nothing() -> None:
    """Interrupt mode, three messages in a row: the second interrupts the first turn before the
    registry has announced it (`turn.stopping` before `turn.started`); what that turn stores after
    its stop must not reach the chat (GD-09)."""
    machine = GatewaySessions()
    machine.boot(mode="interrupt")
    machine.burst(profile="p0", chat="a", size=3, crash=False)
    machine.nothing_of_a_stopped_turn_reaches_the_chat()
    machine.teardown()


def test_interrupt_mode_redirects_the_running_turn() -> None:
    """`main`'s interrupt mode with an agent that takes the message: one turn answers both
    messages, once, and nothing runs twice."""
    machine = GatewaySessions()
    machine.boot(mode="redirect")
    machine.send(profile="p0", chat="a")
    machine.send(profile="p0", chat="a")
    machine.release(profile="p0")
    profile = machine.profiles["p0"]
    assert [text for _session, text in profile.world.started] == ["p0/a/1", "p0/a/2"]
    assert profile.shown() == ["echo:p0/a/1\np0/a/2"]
    machine.teardown()


def test_inputs_kept_by_both_stores_run_in_arrival_order() -> None:
    """Seed 65381854570146913467269819662698996158 (found by the platforms lead), shrunk: steer
    mode; the second message of the first burst reaches the session before its row exists, so only
    the gateway's ledger keeps it; the next bursts are queued by the session itself; the process
    restarts while each is held. The session's own queue was recovered first at start, so message 3
    ran before message 2. Now the gateway resends what it kept, in arrival order, before the
    session's queue is run (`Runtime.recover`), and a resend adopts the queued input it names
    (`Live.orphans`). Broken variant (the session queue recovered at start, as before):
    `_refs/tmp/gateway/broken/run3/seed-recover-first.txt`."""
    machine = GatewaySessions()
    machine.boot(mode="steer")
    machine.burst(profile="p0", chat="a", size=2, crash=False)
    for _ in range(3):
        machine.burst(profile="p0", chat="a", size=2, crash=True)
        machine.chats_run_in_arrival_order()
    machine.teardown()


def test_a_held_steer_only_the_gateway_kept_stays_held_across_a_restart() -> None:
    """Seed 329966913602456034705573964205238930230, shrunk: steer mode, a burst of three into a new chat (the
    two steers reach the session before its row exists, so only the gateway's ledger keeps them), `/stop` holds
    the two, the process restarts. The gateway resends what it kept; the resent steers must wait, held, for
    `/queue` (item 33) as the stored holds say, not run by themselves at start; and the chat is not told again
    that they steer (busy acks on for the new process)."""
    machine = GatewaySessions()
    machine.boot(mode="steer")
    machine.burst(profile="p1", chat="b", size=3, crash=False)
    machine.stop_chat(profile="p1", chat="b")
    profile = machine.profiles["p1"]
    profile.tree["display"] = {**profile.tree["display"], "busy_ack_enabled": True}
    machine.restart(profile="p1")
    machine.a_held_message_waits_for_queue()
    assert [shown.text for shown in profile.adapter.chat.messages.values()] == []
    machine.teardown()
