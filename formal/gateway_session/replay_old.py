"""Replay the gateway_session counterexamples on the REAL baseline code, one step per TLA+ action.

    V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
    BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/gateway_session/home-$RANDOM \
      /home/dev/workspaces/_refs/b.sh $V/python formal/gateway_session/replay_old.py

Six sections, each in its own subprocess with its own HERMES_HOME / HERMES_RUNTIME_DIR under
BENCH_HOME (fresh module state, nothing under ~/.hermes):

  A  GatewaySessionOld.cfg          FollowUpsDeliveredOnceInOrder (GD-08)
  B  GatewaySessionOld_Stop.cfg     NoStaleOutput                 (GD-09)
  C  TuiClaimOld.cfg                OneBusyOwner                  (T9, Stop clears a claim it does not own)
  C2 TuiClaimOld_Window.cfg         OneBusyOwner                  (T9, prompt.submit check-then-claim)
  D  EventSeqOld.cfg                ReplayCoversEverySeq          (T5, gap after replay)
  D2 EventSeqOld_Order.cfg          WireInSeqOrder                (T5, reordering)

Real code: GatewayRunner, DiscordAdapter, the session authority (durable admission FIFO, its
SQLite store), agent.interrupt_control.InterruptControlMixin (steer buffer, interrupt),
agent.turn_finalizer._settle_leftover_steer, the tui_gateway server (prompt.submit through
handle_request, _maybe_schedule_auto_continue, _interrupt_session_turn, _run_prompt_submit,
write_json, event_replay).

Patched, and why:
  * the model: run_agent.AIAgent (gateway) and the session's agent (TUI) are FakeAgent, whose
    run_conversation records what reached the model and waits for the replay to release it;
  * the network: model-metadata context-length lookup, DiscordAdapter.send (records the chat),
    the TUI client pipe (server._real_stdout) and the WebSocket (a fake transport that can drop);
  * the interleaving: a wrapper that pauses and then calls the REAL function at the exact line
    where the model splits a step (B: _record_delivery_obligation, the first await of the
    queued-lane send; C: _ensure_active_session_slot inside the auto-continue kickoff; C2:
    _claim_submit_turn after prompt.submit's idle check; D/D2: right after _stamp_event).
"""
from __future__ import annotations

import asyncio
import io
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

SECTIONS = [
    ("A", "FollowUpsDeliveredOnceInOrder", "GatewaySessionOld.cfg"),
    ("B", "NoStaleOutput", "GatewaySessionOld_Stop.cfg"),
    ("C", "OneBusyOwner", "TuiClaimOld.cfg"),
    ("C2", "OneBusyOwner", "TuiClaimOld_Window.cfg"),
    ("D", "ReplayCoversEverySeq", "EventSeqOld.cfg"),
    ("D2", "WireInSeqOrder", "EventSeqOld_Order.cfg"),
]


_OUT = sys.stdout  # tui_gateway.server points sys.stdout at stderr on import (stdout is its RPC pipe)


def say(*parts):
    print(*parts, file=_OUT, flush=True)


def wait_for(pred, what, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    say(f"   (timed out waiting for {what})")
    return False


def verdict(invariant, ok, why):
    say(f"VERDICT {invariant} {'REPRODUCED' if ok else 'NOT'} {why}")


def isolate_home():
    home = Path(os.environ["HERMES_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    os.environ["HERMES_RUNTIME_DIR"] = str(home / "_runtime")
    os.environ["HOME"] = str(home / "_userhome")
    Path(os.environ["HOME"]).mkdir(exist_ok=True)
    return home


# ---------------------------------------------------------------------------------------------
# A, B: the messaging gateway (runner + Discord adapter + session authority), fake model
# ---------------------------------------------------------------------------------------------

def gateway_section(section):
    home = isolate_home()
    os.environ["DISCORD_ALLOWED_USERS"] = "42"
    os.environ["DISCORD_HOME_CHANNEL"] = "42"
    (home / "config.yaml").write_text(
        "model:\n  default: fake-model\n  provider: custom\n  base_url: http://127.0.0.1:9/v1\n"
        "display:\n  busy_input_mode: steer\n  streaming: false\n  tool_progress: off\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake\nCUSTOM_API_KEY=sk-fake\n")

    import agent.model_metadata as mm
    mm.get_model_context_length = lambda *a, **k: 100_000

    async def ctx_len(*a, **k):
        return 100_000
    mm.get_model_context_length_async = ctx_len

    from agent.agent_init import _CONTROL_STATE, _TURN_STATE, _set_defaults
    from agent.interrupt_control import InterruptControlMixin
    from agent.turn_finalizer import _settle_leftover_steer
    import run_agent

    class FakeAgent(InterruptControlMixin):
        """Only the model call is fake. steer()/interrupt() and the turn-end hand-back of a
        leftover steer are the real mixin and turn_finalizer code."""
        by_key = {}

        def __init__(self, **kwargs):
            _set_defaults(self, _CONTROL_STATE)
            _set_defaults(self, _TURN_STATE)
            self.model = kwargs.get("model", "fake-model")
            self.session_id = kwargs.get("session_id")
            self.received = []
            self.model_gate = threading.Event()
            self.hold_after_finalize = None
            self.in_call = threading.Event()
            FakeAgent.by_key[kwargs.get("gateway_session_key")] = self

        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return None

        def run_conversation(self, user_message, conversation_history=None, **kwargs):
            self.received.append(user_message)
            self.in_call.set()
            self.model_gate.wait(20)
            self.model_gate.clear()
            self.in_call.clear()
            result = {"final_response": f"answer to {user_message!r}", "messages": [], "completed": True}
            _settle_leftover_steer(self, result)  # agent/turn_finalizer.py:651
            hold, self.hold_after_finalize = self.hold_after_finalize, None
            if hold is not None:
                hold.wait(20)
            return result

    run_agent.AIAgent = FakeAgent
    asyncio.run(_gateway_main(section, FakeAgent))


async def _until(pred, what, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.01)
    say(f"   (timed out waiting for {what})")
    return False


async def _gateway_main(section, FakeAgent):
    from gateway.config import GatewayConfig, Platform, PlatformConfig
    from gateway.platforms.base import SendResult
    from gateway.platforms.event import MessageEvent
    from gateway.run import GatewayRunner
    from gateway.session_authority import initialize_session_authority
    from plugins.platforms.discord.adapter import DiscordAdapter

    runner = GatewayRunner(GatewayConfig())
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token="fixture-token", typing_indicator=False))
    chat = []

    async def send(chat_id, content, reply_to=None, metadata=None):
        chat.append(content)
        say(f"      chat <- {content[:72]!r}")
        return SendResult(success=True, message_id=f"sent{len(chat)}")
    adapter.send = send
    adapter.gateway_runner = runner
    runner.adapters = {Platform.DISCORD: adapter}
    # Production start always builds the authority (gateway/run_bootstrap.py -> session_authority.py:1898).
    authority = await initialize_session_authority(runner, profile_id="default", instance_id="owner")
    runner._wire_adapter_handlers(adapter)
    source = adapter.build_source(chat_id="42", chat_type="dm", user_id="42")
    key = runner.session_store._generate_session_key(source)
    steer_text = "also check the logs"

    def agent():
        return FakeAgent.by_key.get(key)

    def held():
        st = runner._peek_session_state(key)
        return agent() is not None and st is not None and st.turn.agent is agent()

    def msg(text, mid):
        return MessageEvent(text=text, source=source, message_id=mid)

    if section == "A":
        await adapter.handle_message(msg("first", "m1"))
        await _until(lambda: agent() and agent().in_call.is_set(), "turn 1 at the model")
        say("1. MessageArrives(1): adapter.handle_message -> authority admission (idle session)")
        say(f"2. TurnStartsFromFifo: runner._run_agent -> run_conversation; model got {agent().received}")
        await _until(held, "runner holding the agent")
        hold = threading.Event()
        agent().hold_after_finalize = hold
        agent().model_gate.set()
        await _until(lambda: not agent().in_call.is_set(), "the finalizer")
        await asyncio.sleep(0.05)
        say(f"3. AgentFinishes: turn_finalizer._settle_leftover_steer ran (nothing buffered); "
            f"runner still holds the agent: {held()}")
        await adapter.handle_message(msg(steer_text, "m2"))
        await asyncio.sleep(0.3)
        say("4. MessageArrives(2): busy -> _hm_busy_preempt -> _resolve_busy_steer_or_redirect -> "
            f"agent.steer() buffered {agent()._pending_steer!r:.60}")
        hold.set()
        await _until(lambda: not runner._is_session_running(key), "runner release")
        say(f"5. RunnerDrains: _release_running_agent_state; session running: {runner._is_session_running(key)}")
        await _until(lambda: any("answer to 'first'" in c for c in chat), "final")
        await asyncio.sleep(1.0)
        sid = runner.session_store.peek_session_id(key)
        rows = authority.persistence.admissions.list(session_id=sid, pending_only=False)
        pending = agent()._pending_steer or ""
        say(f"6. FinalSent: model received {agent().received}; agent._pending_steer still holds "
            f"{pending!r:.60}; admission rows {[(r.request_id, r.status) for r in rows]}")
        ok = (not runner._is_session_running(key) and agent().received == ["first"]
              and steer_text in pending)
        verdict("FollowUpsDeliveredOnceInOrder", ok,
                "the session is idle, nothing is queued, and the steer sits in the agent's buffer, never sent to the model")
        return

    await adapter.handle_message(msg("first", "m1"))
    await _until(lambda: agent() and agent().in_call.is_set(), "turn 1 at the model")
    await _until(held, "runner holding the agent")
    say(f"1-2. MessageArrives(1), TurnStartsFromFifo: model got {agent().received}")
    await adapter.handle_message(msg(steer_text, "m2"))
    await asyncio.sleep(0.3)
    say(f"3. MessageArrives(2): agent.steer() buffered {agent()._pending_steer!r:.60}")
    real_record = adapter._record_delivery_obligation
    reached, go = asyncio.Event(), asyncio.Event()

    async def paused_record(event, session_key, text_content, *a, **k):
        if "answer to 'first'" in text_content and not reached.is_set():
            reached.set()
            await go.wait()
        return await real_record(event, session_key, text_content, *a, **k)
    adapter._record_delivery_obligation = paused_record
    agent().model_gate.set()
    await _until(reached.is_set, "the queued-lane send")
    g0 = runner._current_session_run_generation(key)
    say("4. AgentFinishes: _settle_leftover_steer moved the steer to result['pending_steer']")
    say(f"5. RunnerDrains: _run_agent_deliver_first_response -> send_final_ledgered for turn 1 "
        f"(run generation {g0}), paused before the write")
    stop = asyncio.create_task(adapter.handle_message(msg("/stop", "m3")))
    await _until(lambda: runner._current_session_run_generation(key) > g0, "Stop accepted")
    await _until(lambda: len(chat) >= 2, "Stop reply", timeout=3)
    g1 = runner._current_session_run_generation(key)
    say(f"6. StopAccepted: /stop -> _invalidate_session_run_generation; run generation {g0} -> {g1}")
    go.set()
    await asyncio.wait_for(stop, 15)
    await asyncio.sleep(1.5)
    after_stop = [c for i, c in enumerate(chat) if i > next((j for j, x in enumerate(chat) if "Stopped" in x), len(chat))]
    say(f"7. FinalSent: the chat after the Stop reply: {[c[:40] for c in after_stop]}")
    if agent().in_call.is_set():
        say(f"   and the leftover steer reached the model after Stop: {[str(r)[-40:] for r in agent().received]}")
        agent().model_gate.set()
        await asyncio.sleep(0.5)
    ok = g1 > g0 and any("answer to 'first'" in c for c in after_stop)
    verdict("NoStaleOutput", ok, f"turn 1's reply (generation {g0}) reached the chat after Stop moved the session to {g1}")


# ---------------------------------------------------------------------------------------------
# C, C2: the tui_gateway busy claim session["running"], fake model
# ---------------------------------------------------------------------------------------------

def claim_section(section):
    home = isolate_home()
    from agent.agent_init import _CONTROL_STATE, _TURN_STATE, _set_defaults
    from agent.interrupt_control import InterruptControlMixin
    from tui_gateway import server
    from tui_gateway.turn_marker import record_turn_start

    server._real_stdout = io.StringIO()  # the client pipe: frames go nowhere

    class FakeAgent(InterruptControlMixin):
        def __init__(self):
            _set_defaults(self, _CONTROL_STATE)
            _set_defaults(self, _TURN_STATE)
            self.model = "fake-model"
            self.session_id = "stored-1"
            self.calls, self.active, self.max_active = [], 0, 0
            self.lock, self.release = threading.Lock(), threading.Event()

        def __getattr__(self, name):
            if name.startswith("__"):
                raise AttributeError(name)
            return None

        def run_conversation(self, user_message, conversation_history=None, **kwargs):
            with self.lock:
                self.active += 1
                self.max_active = max(self.max_active, self.active)
                self.calls.append(str(user_message)[:32])
            self.release.wait(15)  # a slow tool that has not noticed the interrupt yet
            with self.lock:
                self.active -= 1
            return {"final_response": "done", "messages": [], "completed": True}

    agent = FakeAgent()
    ready = threading.Event()
    ready.set()
    sid, key = "rt-1", "stored-1"
    session = {
        "agent": agent, "agent_ready": ready, "session_key": key, "history": [],
        "history_lock": threading.Lock(), "history_version": 0, "running": False,
        "attached_images": [], "image_counter": 0, "cols": 80, "slash_worker": None,
        "show_reasoning": False, "tool_progress_mode": "all", "inflight_turn": None, "transport": None,
    }
    server._sessions[sid] = session
    record_turn_start(home, key, "fix the flaky test")  # a turn a crash left behind

    def submit(text):
        return server.handle_request({"jsonrpc": "2.0", "id": 7, "method": "prompt.submit",
                                      "params": {"session_id": sid, "text": text}})

    if section == "C":
        real_slot, slot_gate = server._ensure_active_session_slot, threading.Event()

        def paused_slot(s_id, sess):
            if threading.current_thread().name.startswith("auto-continue"):
                slot_gate.wait(15)
            return real_slot(s_id, sess)
        server._ensure_active_session_slot = paused_slot
        server._maybe_schedule_auto_continue(sid, session, key)
        wait_for(lambda: session.get("running"), "kickoff claim")
        say(f"1. KickoffClaims: session_auto_continue kickoff set running={session['running']} under history_lock; "
            f"_run_thread={session.get('_run_thread')}")
        server._interrupt_session_turn(sid, session)
        say(f"2. StopArrives: _interrupt_session_turn (no live _run_thread) -> running={session['running']}, "
            f"_turn_cancel_requested={session.get('_turn_cancel_requested')}")
        slot_gate.set()
        wait_for(lambda: agent.active == 1, "kickoff turn body")
        body_unclaimed = agent.active == 1 and session["running"] is False
        say(f"3. KickoffRunsBody: _run_prompt_submit -> _admit_prompt_turn -> run_conversation({agent.calls[0]!r}); "
            f"running={session['running']}")
        resp = submit("now do this instead")
        wait_for(lambda: agent.active == 2, "second body", timeout=5)
        say(f"   consequence: prompt.submit -> {resp.get('result') or resp.get('error')}; "
            f"concurrent run_conversation calls on one agent: {agent.active} {agent.calls}")
        agent.release.set()
        time.sleep(1.0)
        verdict("OneBusyOwner", body_unclaimed,
                "a turn body runs while session['running'] is False (Stop cleared the kickoff's claim); "
                f"a prompt.submit then ran a second body ({agent.max_active} at once)")
        return

    real_claim, claim_gate, at_claim = server._claim_submit_turn, threading.Event(), threading.Event()

    def paused_claim(*a, **k):
        at_claim.set()
        claim_gate.wait(15)
        return real_claim(*a, **k)
    server._claim_submit_turn = paused_claim
    out = {}
    rpc = threading.Thread(target=lambda: out.setdefault("resp", submit("now do this instead")), name="rpc")
    rpc.start()
    wait_for(at_claim.is_set, "prompt.submit past its idle check")
    say(f"1. SubmitChecks: prompt.submit saw running={session['running']} under history_lock and released it")
    server._maybe_schedule_auto_continue(sid, session, key)
    wait_for(lambda: session.get("running"), "kickoff claim")
    say(f"2. KickoffClaims: kickoff set running={session['running']}")
    wait_for(lambda: agent.active == 1, "kickoff body")
    say(f"3. KickoffRunsBody: run_conversation({agent.calls[0]!r})")
    claim_gate.set()
    rpc.join(10)
    wait_for(lambda: agent.active == 2, "second body", timeout=5)
    two = agent.active == 2
    say(f"4. SubmitClaims: _lock_in_submit_turn set running=True without re-reading it -> "
        f"{out.get('resp', {}).get('result')}; concurrent run_conversation calls: {agent.active} {agent.calls}")
    agent.release.set()
    time.sleep(1.0)
    verdict("OneBusyOwner", two, "two turn bodies ran at once on one session's agent")


# ---------------------------------------------------------------------------------------------
# D, D2: tui_gateway event seq stamping vs socket writes
# ---------------------------------------------------------------------------------------------

def seq_section(section):
    isolate_home()
    from tui_gateway import event_replay as er
    from tui_gateway import server

    er.reset_replay_state()
    sid = "s1"

    class Socket:
        """The WebSocket: writes are ordered by its own lock (as the real transports'), it can drop."""
        def __init__(self):
            self.up, self.frames, self.lock = True, [], threading.Lock()

        def write(self, obj):
            with self.lock:
                if not self.up:
                    return False
                self.frames.append(dict(obj["params"]))
                return True

    sock = Socket()
    server._sessions[sid] = {"transport": sock, "history_lock": threading.Lock()}
    real_stamp, hold = er._stamp_event, threading.Event()

    def stamp_then_pause(obj):
        real_stamp(obj)
        if threading.current_thread().name == "turn":
            hold.wait(10)
    er._stamp_event = stamp_then_pause  # write_json imports it per call (server.py:563)

    def frame(kind):
        return {"jsonrpc": "2.0", "method": "event", "params": {"type": kind, "session_id": sid}}

    def wire():
        return [(f["type"], f["seq"]) for f in sock.frames]

    turn = threading.Thread(target=lambda: server.write_json(frame("message.complete")), name="turn")
    turn.start()
    wait_for(lambda: er._replay_next_seq.get(sid, 0) >= 1, "turn stamp")
    say(f"1. ThreadStamps(turn): write_json -> _stamp_event gave message.complete seq {er._replay_next_seq[sid]}")
    tool = threading.Thread(target=lambda: server.write_json(frame("tool.progress")), name="tool")
    tool.start()
    tool.join()
    say(f"2. ThreadStamps(tool): tool.progress seq {er._replay_next_seq[sid]}")
    say(f"3. ThreadWrites(tool): t.write -> wire {wire()}")
    if section == "D2":
        hold.set()
        turn.join()
        say(f"4. ThreadWrites(turn): wire {wire()}")
        seqs = [s for _, s in wire()]
        verdict("WireInSeqOrder", seqs != sorted(seqs),
                f"the socket carried seqs {seqs}: the live client applies seq 1 after seq 2, and a frame "
                "parked during a replay goes through dispatchIfNewer, which drops seq 1 once it has seen 2")
        return
    cursor = max(s for _, s in wire())
    sock.up = False
    say(f"4. SocketDrops: client cursor (json-rpc-gateway.ts recordSeq) = {cursor}")
    hold.set()
    turn.join()
    say(f"5. ThreadWrites(turn): written to the dead socket; wire {wire()}")
    replay = er.events_since(sid, cursor)
    truncated = er.is_truncated(sid, cursor)
    say(f"6. ClientReplays: events_since({cursor}) -> {[(e['type'], e.get('seq')) for e in replay]}, "
        f"truncated={truncated}")
    lost = "message.complete" not in [t for t, _ in wire()] and not replay and not truncated
    verdict("ReplayCoversEverySeq", lost,
            "message.complete (seq 1) was never delivered and the replay from cursor 2 returns nothing, untruncated")


RUNNERS = {"A": gateway_section, "B": gateway_section, "C": claim_section, "C2": claim_section,
           "D": seq_section, "D2": seq_section}


def main():
    if len(sys.argv) == 2:
        RUNNERS[sys.argv[1]](sys.argv[1])
        return 0
    base = Path(os.environ["HERMES_HOME"])
    got, missed = [], []
    for section, invariant, cfg in SECTIONS:
        say(f"\n=== {section}: {cfg} -> {invariant}")
        env = dict(os.environ, HERMES_HOME=str(base / section))
        proc = subprocess.run([sys.executable, __file__, section], env=env, capture_output=True, text=True, timeout=300)
        lines = proc.stdout.splitlines()
        for line in lines:
            if not line.startswith("VERDICT "):
                say(line)
        mark = next((ln for ln in lines if ln.startswith("VERDICT ")), None)
        if mark and mark.split()[2] == "REPRODUCED":
            say(f"   -> {invariant} reproduced: {mark.split(' ', 3)[3]}")
            got.append(f"{invariant} ({cfg})")
        else:
            say(f"   -> {invariant} NOT reproduced (exit {proc.returncode})\n{proc.stderr[-2000:]}")
            missed.append(f"{invariant} ({cfg})")
    say("")
    if missed:
        say(f"NOT REPRODUCED: {', '.join(missed)}" + (f"; reproduced: {', '.join(got)}" if got else ""))
        return 1
    say(f"REPRODUCED: {', '.join(got)} on the real baseline code")
    return 0


if __name__ == "__main__":
    sys.exit(main())
