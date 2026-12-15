"""A person's Stop ends the turn, and nothing they typed starts a turn by itself afterwards unless they asked for
the queue to run on (harness invariant 33), through the real server (`python -m hermes.rpc --stdio`) with
`tests/e2e/fake_provider.py` as the model.

main: a steer left over when the person stops is never run as a new turn (#159085; 34f2ce4cbd, 58d380ced5,
833918ade8); the desktop's Stop holds the queue until new input or Resume (`session.interrupt {hold_queue}`,
26f5606838, c8e16b4d52: a duplicate send does not release it); the terminal UI's Stop lets the queue run
(`turn.interrupt` without `hold`, tests/e2e/test_rpc_conversation.py keeps that case). Two departures, the
operator's (lead, 2026-12-13 23:20; REASONS.md): new input runs before what is held instead of releasing it,
and the hold survives a restart."""

import queue
import signal
import subprocess
import sys
import threading
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

LONG = {"delay": 3.0, "text": "A long answer that never arrives."}


def _started(peer: Any) -> list[str]:
    return [e["event"]["request"] for e in peer.events if e["event"]["kind"] == "turn.started"]


def _queue(peer: Any) -> dict[str, Any]:
    return [e["event"] for e in peer.events if e["event"]["kind"] == "queue.changed"][-1]


def test_a_steer_left_over_at_a_stop_waits_and_runs_only_when_resumed(stdio: Any) -> None:
    peer, _log = stdio([LONG, {"text": "Now with the correction."}])
    peer.call("session.follow", {"session": "s"})
    first = peer.call("turn.send", {"session": "s", "request": "a", "text": "first", "create": {}})
    peer.until("turn.started")
    assert peer.call("turn.send", {"session": "s", "request": "b", "text": "use pnpm", "mode": "steer"})
    assert peer.call("turn.interrupt", {"session": "s"})["turn"] == first["turn"]
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "interrupted"
    peer.call("ping", {})
    assert _started(peer) == ["a"]                       # the person's Stop is not followed by a turn they never sent
    held = _queue(peer)
    assert held["held"] and [q["request"] for q in held["queue"]] == ["b"]
    assert peer.call("session.follow", {"session": "s", "epoch": "stale"})["head"] >= 1
    assert peer.events[-1]["event"]["state"]["held"] is True   # a client joining now draws it paused
    mark = len(peer.events)
    resumed = peer.call("turn.resume", {"session": "s"})
    assert resumed["turn"] is not None
    assert peer.until("turn.finished", since=mark, timeout=30)["event"]["outcome"] == "answered"
    assert _started(peer) == ["a", "b"] and _queue(peer)["held"] is False


def test_a_stop_that_holds_keeps_the_queue_and_new_input_runs_first(stdio: Any) -> None:
    """The operator's rule (lead, 2026-12-13 23:20): after Stop the next message goes first and what was held
    stays held until released. `main` instead lets new input release the hold and runs the held rows first
    (c8e16b4d52); REASONS.md has the row."""
    peer, _log = stdio([LONG, {"text": "Third answer."}, {"text": "Second answer."}])
    peer.call("session.follow", {"session": "h"})
    first = peer.call("turn.send", {"session": "h", "request": "a", "text": "first", "create": {}})
    peer.until("turn.started")
    assert peer.call("turn.send", {"session": "h", "request": "b", "text": "second"})["status"] == "queued"
    assert peer.call("turn.interrupt", {"session": "h", "hold": True})["turn"] == first["turn"]
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "interrupted"
    peer.call("ping", {})
    held = _queue(peer)
    assert _started(peer) == ["a"] and held["held"] and [(q["request"], q["held"]) for q in held["queue"]] == [
        ("b", True)]
    again = peer.call("turn.send", {"session": "h", "request": "b", "text": "second"})   # a resend is not new input
    assert again["duplicate"] and _started(peer) == ["a"]
    assert peer.call("turn.send", {"session": "h", "request": "c", "text": "third"})["status"] == "started"
    peer.pump(lambda: [e["event"]["outcome"] for e in peer.events
                       if e["event"]["kind"] == "turn.finished"] == ["interrupted", "answered"], timeout=60)
    peer.call("ping", {})
    assert _started(peer) == ["a", "c"] and _queue(peer)["held"]          # still held after the new turn
    mark = len(peer.events)
    assert peer.call("turn.resume", {"session": "h"})["turn"] is not None
    assert peer.until("turn.finished", since=mark, timeout=30)["event"]["outcome"] == "answered"
    assert _started(peer) == ["a", "c", "b"] and not _queue(peer)["held"]
    stored = peer.call("sessions.messages", {"session": "h"})["messages"]
    assert [m["id"] for m in stored if m["role"] == "user"] == ["a", "c", "b"]


def test_what_a_stop_held_stays_held_when_the_server_is_killed_and_restarted(world: Any, tmp_path: Any) -> None:
    """The lead's design: held messages survive a restart of the server (stored, not in memory). `main` keeps the
    hold in memory, so its restart runs them (gateway/session_queue_hold.py)."""
    home, _log = world([LONG, {"text": "Second answer."}])
    server, peer = _serve(home)
    try:
        peer.call("session.follow", {"session": "k"})
        peer.call("turn.send", {"session": "k", "request": "a", "text": "first", "create": {}})
        peer.until("turn.started")
        assert peer.call("turn.send", {"session": "k", "request": "b", "text": "second"})["status"] == "queued"
        peer.call("turn.interrupt", {"session": "k", "hold": True})
        peer.until("turn.finished", since=0)
        peer.call("ping", {})
        assert _queue(peer)["held"]
    finally:
        server.send_signal(signal.SIGKILL)
        server.wait(timeout=10)
    server, peer = _serve(home)
    try:
        peer.call("session.follow", {"session": "k"})
        state = peer.until("reset", since=0)["event"]["state"]
        assert state["turn"] is None and [(q["request"], q["held"]) for q in state["queue"]] == [("b", True)]
        peer.call("ping", {})
        assert _started(peer) == []                                     # the restart ran nothing
        mark = len(peer.events)
        assert peer.call("turn.resume", {"session": "k"})["turn"] is not None
        assert peer.until("turn.finished", since=mark, timeout=30)["event"]["outcome"] == "answered"
        assert _started(peer) == ["b"]
    finally:
        server.kill()
        server.wait(timeout=10)


def _serve(home: Any) -> tuple[subprocess.Popen[bytes], Any]:
    """A server on *home* the test can kill, and its client."""
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=conversation.environ(home),
                            cwd=home)
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout
    lines: queue.Queue[bytes] = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line) for line in iter(stdout.readline, b"")], daemon=True).start()

    def send(text: str) -> None:
        stdin.write(text.encode() + b"\n")
        stdin.flush()

    def recv(timeout: float) -> str:
        try:
            return lines.get(timeout=timeout).decode()
        except queue.Empty:
            raise TimeoutError(f"nothing from the server for {timeout:.0f}s") from None

    peer = conversation.Peer(send, recv)
    peer.call("hello", {"protocol": 1, "client": "e2e"})
    return proc, peer


def test_messages_queued_behind_a_turn_lost_with_the_server_wait_until_resumed(world: Any) -> None:
    """Harness 34: the server dies while a person's turn runs, with a message queued behind it. The restarted
    server never runs that follower by itself (before: it ran at boot, behind a turn nobody was told was lost);
    it waits, held, until the person resumes the queue. main pauses the session's queue behind a turn lost across
    an unclean restart and warns at startup (gateway/run_inbound.py:712-716, 00acf2946a)."""
    home, _log = world([{"delay": 8.0, "text": "never arrives"}, {"text": "Follower answered."}])
    server, peer = _serve(home)
    try:
        peer.call("session.follow", {"session": "lost"})
        peer.call("turn.send", {"session": "lost", "request": "l-1", "text": "Slow one.", "create": {}})
        peer.until("turn.started")
        assert peer.call("turn.send", {"session": "lost", "request": "l-2", "text": "Follower."})["status"] == "queued"
    finally:
        server.send_signal(signal.SIGKILL)
        server.wait(timeout=10)
    server, peer = _serve(home)
    try:
        peer.call("session.follow", {"session": "lost"})
        state = peer.until("reset", since=0)["event"]["state"]
        assert state["turn"] is None and [(q["request"], q["held"]) for q in state["queue"]] == [("l-2", True)]
        peer.call("ping", {})
        assert _started(peer) == []
        # A resend of the lost request (a client that never heard back) is answered unknown, not done, and runs
        # nothing: what the lost turn did before the server died is unknown (main fences it `unknown`).
        resent = peer.call("turn.send", {"session": "lost", "request": "l-1", "text": "Slow one."})
        assert (resent["status"], resent["duplicate"]) == ("unknown", True)
        assert _started(peer) == []
        mark = len(peer.events)
        assert peer.call("turn.resume", {"session": "lost"})["turn"] is not None
        assert peer.until("turn.finished", since=mark, timeout=30)["event"]["outcome"] == "answered"
        assert _started(peer) == ["l-2"]
    finally:
        server.kill()
        server.wait(timeout=10)
