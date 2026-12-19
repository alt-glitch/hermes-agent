"""A dangerous command's approval through the real server: `python -m hermes.rpc --stdio`, the real
tools package (detector, gate, terminal), `tests/e2e/fake_provider.py` as the model.

Each case runs a real `rm -rf` on a directory whose name holds a zero-width space. The person is
shown the gate's display copy (`\\u200b` spelled out), the shell runs the real bytes: the directory
is gone only when someone allowed it. Outcomes: allowed once, allowed for the session (the second
identical command is not asked), denied, expired (`approvals.timeout`), withdrawn by an interrupt.
"""

import json
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared
HIDDEN = "victim​dir"


def _rm(target: Path) -> dict[str, Any]:
    return {"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]}


def _target(log: Path) -> Path:
    target = log.parent / "work" / HIDDEN
    target.mkdir(parents=True, exist_ok=True)
    return target


def _closed(peer: conversation.Peer) -> list[dict[str, Any]]:
    return [e["event"] for e in peer.events if e["event"]["kind"] == "prompt.closed"]


def _tool_result(peer: conversation.Peer, session: str) -> dict[str, Any]:
    rows = peer.call("sessions.messages", {"session": session})["messages"]
    return json.loads(next(m for m in rows if m["role"] == "tool")["parts"][0]["content"])


def _start(stdio: Any, steps: list[dict[str, Any]], session: str, extra_config: str = "") -> tuple[Any, Path]:
    peer, log = stdio(steps)
    if extra_config:
        config = log.parent / "home" / "config.yaml"
        config.write_text(config.read_text() + extra_config)
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": f"{session}-1", "text": "delete it",
                            "create": {"source": "tui", "cwd": str(log.parent)}})
    return peer, log


def test_allowed_once_runs_the_real_command_shown_with_nothing_hidden(stdio: Any, tmp_path: Path) -> None:
    target = _target(tmp_path / "requests.jsonl")
    peer, _log = _start(stdio, [_rm(target), {"text": "Removed."}], "ap-once")
    prompt = peer.until("prompt.opened")["event"]["prompt"]
    assert prompt["kind"] == "approval" and prompt["call"] == peer.until("tool.started", since=0)["event"]["call"]
    assert prompt["title"] == ("delete in root path; invisible or bidirectional Unicode control character "
                               "(possible obfuscation)")
    assert prompt["detail"] == f"rm -rf {target}".replace("​", "\\u200b")  # spelled out, not hidden
    assert prompt["choices"] == ["once", "session", "always", "deny"]
    assert prompt["expires_at"] is not None and prompt["expires_at"] > 0
    assert target.exists()
    answer = {"kind": "approval", "decision": "once"}
    assert peer.call("turn.respond", {"session": "ap-once", "prompt": prompt["id"], "answer": answer})["accepted"]
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    assert _closed(peer) == [{"kind": "prompt.closed", "prompt": prompt["id"], "outcome": "answered", "reason": None}]
    assert not target.exists()  # the real name, with its zero-width space, was removed
    assert _tool_result(peer, "ap-once")["exit_code"] == 0


def test_allowed_for_the_session_asks_once_for_two_identical_commands(stdio: Any, tmp_path: Path) -> None:
    target = _target(tmp_path / "requests.jsonl")
    peer, _log = _start(stdio, [_rm(target), _rm(target), {"text": "Both done."}], "ap-session")
    prompt = peer.until("prompt.opened")["event"]["prompt"]
    answer = {"kind": "approval", "decision": "session"}
    assert peer.call("turn.respond", {"session": "ap-session", "prompt": prompt["id"], "answer": answer})["accepted"]
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    assert [e["event"]["kind"] for e in peer.events].count("prompt.opened") == 1
    assert [e["event"]["kind"] for e in peer.events].count("tool.finished") == 2
    assert not target.exists()


def test_denied_runs_nothing_and_the_model_hears_it(stdio: Any, tmp_path: Path) -> None:
    target = _target(tmp_path / "requests.jsonl")
    peer, log = _start(stdio, [_rm(target), {"text": "Understood, I did not run it."}], "ap-deny")
    prompt = peer.until("prompt.opened")["event"]["prompt"]
    answer = {"kind": "approval", "decision": "deny"}
    assert peer.call("turn.respond", {"session": "ap-deny", "prompt": prompt["id"], "answer": answer})["accepted"]
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    assert target.exists()
    finished = peer.until("tool.finished", since=0)["event"]
    assert finished["end"] == "refused" and finished["is_error"] and finished["refused_by"] == "person"
    history = peer.call("sessions.messages", {"session": "ap-deny"})["messages"]
    tool, = [message for message in history if message["role"] == "tool"]
    assert tool["id"] == finished["result"]
    assert tool["parts"][0]["end"] == finished["end"] and tool["parts"][0]["is_error"]
    # A reopened conversation draws who refused and how long it waited, as the live one did (terminal R7).
    ending = tool["parts"][0]["ending"]
    assert ending["end"] == "refused" and ending["refused_by"] == "person" and ending["duration_s"] >= 0
    result = _tool_result(peer, "ap-deny")
    assert result["status"] == "blocked" and "denied" in result["error"].lower()
    sent = [json.loads(line)["body"] for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools")]
    assert sent[-1]["messages"][-1]["role"] == "tool"


def test_a_client_joining_mid_turn_reads_who_refused_from_the_stored_row(stdio: Any, tmp_path: Path) -> None:
    """The refused call's row is stored when the call ends, so a client that attaches while the turn still runs
    (here: the second card is open) learns who refused it from the history, without the live event."""
    target = _target(tmp_path / "requests.jsonl")
    peer, _log = _start(stdio, [_rm(target), _rm(target), {"text": "Left it."}], "ap-join")
    deny = {"kind": "approval", "decision": "deny"}
    first = peer.until("prompt.opened")["event"]["prompt"]
    assert peer.call("turn.respond", {"session": "ap-join", "prompt": first["id"], "answer": deny})["accepted"]
    opened = [i for i, e in enumerate(peer.events) if e["event"]["kind"] == "prompt.opened"]
    after_first = opened[0] + 1
    second = peer.until("prompt.opened", since=after_first)["event"]["prompt"]
    assert second["id"] != first["id"]
    history = peer.call("sessions.messages", {"session": "ap-join"})["messages"]
    tool, = [message for message in history if message["role"] == "tool"]
    assert tool["parts"][0]["ending"]["refused_by"] == "person"
    assert peer.call("turn.respond", {"session": "ap-join", "prompt": second["id"], "answer": deny})["accepted"]
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"


def test_nobody_answering_expires_the_card_and_runs_nothing(stdio: Any, tmp_path: Path) -> None:
    target = _target(tmp_path / "requests.jsonl")
    peer, _log = _start(stdio, [_rm(target), {"text": "It timed out."}], "ap-late", "approvals:\n  timeout: 1\n")
    prompt = peer.until("prompt.opened")["event"]["prompt"]
    assert prompt["expires_at"] - prompt["expires_at"] // 1 >= 0  # a number the client can count down to
    assert peer.until("turn.finished", since=0, timeout=30)["event"]["outcome"] == "answered"
    assert _closed(peer) == [{"kind": "prompt.closed", "prompt": prompt["id"], "outcome": "expired", "reason": None}]
    late = peer.call("turn.respond", {"session": "ap-late", "prompt": prompt["id"],
                                      "answer": {"kind": "approval", "decision": "once"}})
    assert late == {"accepted": False, "closed": "expired", "reason": None}   # it says why (harness 44)
    assert target.exists()
    result = _tool_result(peer, "ap-late")
    assert result["status"] == "blocked" and "timed out" in result["error"].lower()
    assert peer.until("tool.finished", since=0)["event"]["refused_by"] == "expired"   # nobody answered, not "you"


def test_an_interrupt_while_asking_withdraws_the_card_and_runs_nothing(stdio: Any, tmp_path: Path) -> None:
    target = _target(tmp_path / "requests.jsonl")
    peer, _log = _start(stdio, [_rm(target)], "ap-stop")
    prompt = peer.until("prompt.opened")["event"]["prompt"]
    peer.call("turn.interrupt", {"session": "ap-stop"})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "interrupted"
    assert _closed(peer) == [{"kind": "prompt.closed", "prompt": prompt["id"], "outcome": "withdrawn",
                             "reason": "turn_ended"}]
    state = peer.call("session.follow", {"session": "ap-stop", "epoch": "stale"})
    assert state["head"] >= 1 and peer.events[-1]["event"]["state"]["prompts"] == []
    assert target.exists()


def test_yolo_from_the_terminal_ui_skips_the_card_for_this_conversation_until_turned_off(stdio: Any,
                                                                                        tmp_path: Path) -> None:
    """`/yolo` (main's terminal UI: "yolo on" / "yolo off") bypasses the approval for the conversation:
    the dangerous command runs without a card; turned off, the next one asks again."""
    first, second = tmp_path / "work" / "first", tmp_path / "work" / "second"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    peer, _log = stdio([{"text": "Hi."}, _rm(first), {"text": "Removed."}, _rm(second), {"text": "Asked."}])
    peer.call("hello", {"protocol": 1, "client": "tui"})
    peer.call("session.follow", {"session": "yolo"})
    peer.call("turn.send", {"session": "yolo", "request": "y-1", "text": "hello",
                            "create": {"source": "tui", "cwd": str(tmp_path)}})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    assert peer.call("commands.run", {"session": "yolo", "request": "y-2", "line": "/yolo"})["output"] == "yolo on"
    mark = len(peer.events)
    peer.call("turn.send", {"session": "yolo", "request": "y-3", "text": "delete the first"})
    assert peer.until("turn.finished", since=mark)["event"]["outcome"] == "answered"
    assert "prompt.opened" not in [e["event"]["kind"] for e in peer.events[mark:]]
    assert not first.exists()
    assert peer.call("commands.run", {"session": "yolo", "request": "y-4", "line": "/yolo"})["output"] == "yolo off"
    mark = len(peer.events)
    peer.call("turn.send", {"session": "yolo", "request": "y-5", "text": "delete the second"})
    prompt = peer.until("prompt.opened", since=mark)["event"]["prompt"]
    assert peer.call("turn.respond", {"session": "yolo", "prompt": prompt["id"],
                                      "answer": {"kind": "approval", "decision": "deny"}})["accepted"]
    assert peer.until("turn.finished", since=mark)["event"]["outcome"] == "answered"
    assert second.exists()


def test_a_command_that_is_never_allowed_is_refused_by_the_hard_line_without_asking(stdio: Any) -> None:
    peer, _log = _start(stdio, [{"tool_calls": [{"name": "terminal", "arguments": {"command": "rm -rf /"}}]},
                                {"text": "Refused."}], "ap-hard")
    finished = peer.until("tool.finished", since=0)["event"]
    assert finished["end"] == "refused" and finished["refused_by"] == "hard_block"
    assert "prompt.opened" not in [e["event"]["kind"] for e in peer.events]
