"""A background child's dangerous command is put to the person through whichever turn of the parent conversation runs
then, through the real server (`python -m hermes.rpc --stdio`), the real agent, gate and terminal, with
`tests/e2e/fake_provider.py` as the model (harness invariant 42; `main`'s notify lease, approval/notify_lease.py,
#133514: the session's notifier while a turn is registered; unregister_gateway_notify withdraws the wait when that
turn ends).

The child reads FIFO `child` before its `rm -rf`, and the parent's second turn reads FIFO `parent`: opening `parent`
for writing returns once that turn runs its command, and closing it lets the turn end. So the child asks while the
parent's later turn runs, at a moment the test chose.
"""

import os
import threading
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _script(child: Path, parent: Path, target: Path) -> list[dict[str, Any]]:
    def run(command: str) -> dict[str, Any]:
        return {"tool_calls": [{"name": "terminal", "arguments": {"command": command}}]}

    return [{"when": "Tidy up", "tool_calls": [{"name": "delegate_task", "arguments": {"goal": "Clean the build"}}]},
            {"when": "Tidy up", "text": "Dispatched."},
            {"when": "Clean the build", **run(f"cat {child}")},
            {"when": "Clean the build", **run(f"rm -rf {target}")},
            {"when": "Clean the build", "text": "Cleaned up."},
            {"when": "Tidy up", **run(f"cat {parent}")},
            {"when": "Tidy up", "text": "Turn two is done."},
            {"when": "Tidy up", "text": "Noted the result."}]


def _later_turn(tmp_path: Path, world: Any, stdio: Any) -> tuple[Any, Path, Path, Path]:
    child, parent, target = tmp_path / "child", tmp_path / "parent", tmp_path / "work" / "build"
    target.mkdir(parents=True)
    os.mkfifo(child)
    os.mkfifo(parent)
    world(_script(child, parent, target))
    peer, _ = stdio(None)
    peer.call("session.follow", {"session": "bg"})
    peer.call("turn.send", {"session": "bg", "request": "t-1", "text": "Tidy up.", "create": {"source": "tui"}})
    peer.until("turn.finished", timeout=60)
    peer.call("turn.send", {"session": "bg", "request": "t-2", "text": "Anything else?"})
    return peer, child, parent, target


def _release(fifo: Path) -> None:
    with fifo.open("w"):
        pass


def _started(peer: Any, request: str) -> str:
    return next(e["event"]["turn"] for e in peer.events
                if e["event"]["kind"] == "turn.started" and e["event"]["request"] == request)


def _open_while(parent: Path, act: Any) -> Any:
    """Hold the parent's later turn in its command while *act* runs (from another thread: opening a FIFO blocks)."""
    held = threading.Event()
    done = threading.Event()

    def hold() -> None:
        with parent.open("w"):
            held.set()
            done.wait(120)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert held.wait(60), "the parent's later turn never ran its command"
    try:
        return act()
    finally:
        done.set()
        holder.join(60)


def test_a_background_childs_command_is_asked_in_the_parents_later_turn(world: Any, stdio: Any,
                                                                         tmp_path: Path) -> None:
    peer, child, parent, target = _later_turn(tmp_path, world, stdio)

    def ask() -> dict[str, Any]:
        _release(child)
        prompt = peer.until("prompt.opened", timeout=60)["event"]["prompt"]
        answer = {"kind": "approval", "decision": "once"}
        assert peer.call("turn.respond", {"session": "bg", "prompt": prompt["id"], "answer": answer})["accepted"]
        peer.pump(lambda: any(e["event"]["kind"] == "delegation.changed"
                              and e["event"]["delegation"]["children"][0]["state"]["kind"] == "succeeded"
                              for e in peer.events), timeout=60)
        return prompt

    prompt = _open_while(parent, ask)
    assert prompt["turn"] == _started(peer, "t-2")          # shown in the turn that was running, not the first
    assert prompt["kind"] == "approval" and f"rm -rf {target}" in prompt["detail"]
    assert not target.exists()


def test_a_background_childs_question_closes_with_the_parent_turn_it_was_shown_in(world: Any, stdio: Any,
                                                                                    tmp_path: Path) -> None:
    peer, child, parent, target = _later_turn(tmp_path, world, stdio)

    def ask() -> dict[str, Any]:
        _release(child)
        return peer.until("prompt.opened", timeout=60)["event"]["prompt"]

    prompt = _open_while(parent, ask)   # the later turn ends without an answer
    closed = peer.until("prompt.closed", timeout=60)["event"]
    assert closed["prompt"] == prompt["id"]
    peer.pump(lambda: any(e["event"]["kind"] == "delegation.changed"
                          and e["event"]["delegation"]["children"][0]["state"]["kind"] == "succeeded"
                          for e in peer.events), timeout=60)
    assert target.exists()
