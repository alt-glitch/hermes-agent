"""What a client reads back through the real server (`python -m hermes.rpc --stdio`, the fake model):
rewinding history (`sessions.rewind`, `history.rewound`), a failed turn's stored notice
(`display_kind`), history after compactions (each message once), a tool line's preview, and the
launch options a client hands a new conversation."""

import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared
Peer = conversation.Peer


def _ids(peer: Peer, session: str) -> list[str]:
    return [m["id"] for m in peer.call("sessions.messages", {"session": session, "limit": 500})["messages"]]


def test_a_rewind_takes_back_the_end_and_a_repeat_removes_nothing(stdio: Any) -> None:
    peer, _log = stdio([{"text": "First answer."}, {"text": "Second answer."}, {"delay": 3.0, "text": "Slow."}])
    peer.call("session.follow", {"session": "rw"})
    for n in (1, 2):
        peer.call("turn.send", {"session": "rw", "request": f"rw-{n}", "text": f"ask {n}", "create": {}})
        assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    before = _ids(peer, "rw")
    assert before[0] == "rw-1" and before[2] == "rw-2" and len(before) == 4

    done = peer.call("sessions.rewind", {"session": "rw", "through": "rw-2"})
    assert done == {"removed": before[2:], "text": "ask 2", "last_message": before[1]}
    event = peer.until("history.rewound", since=0)["event"]
    assert event == {"kind": "history.rewound", "removed": before[2:], "last_message": before[1]}
    assert _ids(peer, "rw") == before[:2]
    peer.call("session.follow", {"session": "rw", "epoch": "stale"})  # a late joiner agrees
    assert peer.events[-1]["event"]["state"]["last_message"] == before[1]
    assert peer.call("sessions.rewind", {"session": "rw", "through": "rw-2"})["removed"] == []

    peer.call("turn.send", {"session": "rw", "request": "rw-3", "text": "ask 3"})  # an edit: send again
    peer.until("turn.started")
    refused = peer.request("sessions.rewind", {"session": "rw", "through": "rw-1"})
    peer.pump(lambda: refused in peer.replies)
    assert peer.replies.pop(refused)["error"]["data"]["kind"] == "busy"
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    assert _ids(peer, "rw")[:3] == [before[0], before[1], "rw-3"]


def test_a_failed_turn_leaves_a_marked_notice_a_reopened_session_shows(stdio: Any) -> None:
    refused = {"status": 400, "error": "Invalid request: the model refused the message format"}
    peer, _log = stdio([refused])
    peer.call("session.follow", {"session": "ft"})
    peer.call("turn.send", {"session": "ft", "request": "ft-1", "text": "hello", "create": {}})
    finished = peer.until("turn.finished")["event"]
    assert finished["outcome"] == "failed" and finished["error"]
    live = [e["event"]["message"] for e in peer.events if e["event"]["kind"] == "message.committed"]
    rows = peer.call("sessions.messages", {"session": "ft"})["messages"]
    notice = [m for m in rows if m["display_kind"] == "failed_turn"]
    assert len(notice) == 1 and notice[0]["role"] == "assistant" and notice[0]["id"] in {m["id"] for m in live}
    assert rows[0]["id"] == "ft-1" and rows[0]["display_kind"] is None


def test_tool_lines_carry_mains_preview(stdio: Any) -> None:
    peer, _log = stdio(conversation.TOOL_TURN)
    peer.call("session.follow", {"session": "pv"})
    peer.call("turn.send", {"session": "pv", "request": "pv-1", "text": "Run echo.", "create": {}})
    started = peer.until("tool.started")["event"]
    assert started["preview"] == "echo hello-from-tool" and started["labels"] == []
    peer.until("turn.finished")


def test_launch_options_reach_the_new_conversation(stdio: Any, tmp_path: Path) -> None:
    peer, _log = stdio([{"text": "ok"}])
    create = {"source": "tui", "toolsets": ["file"], "cwd": str(tmp_path)}
    info = peer.call("session.info", {"session": "lo", "create": create})
    assert {group["toolset"] for group in info["tools"]} <= {"file", "other"}
    assert any(group["toolset"] == "file" for group in info["tools"])
    peer.call("session.follow", {"session": "lo"})
    peer.call("turn.send", {"session": "lo", "request": "lo-1", "text": "hi", "create": create})
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"


@pytest.fixture
def measured(tmp_path: Path) -> Iterator[Callable[[list[dict[str, Any]], str], Peer]]:
    """A server on a provider that reports sizes as a real one would, so compaction triggers."""
    servers, procs = [], []

    def start(steps: list[dict[str, Any]], config: str) -> Peer:
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        home.mkdir(exist_ok=True)
        server = conversation.fake_provider.serve(steps, log, "## Goal\nRead the files.", measured=True,
                                                  prefix_tokens=2_000)
        servers.append(server)
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n" + config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=conversation.environ(home),
                                cwd=home)
        procs.append(proc)
        assert proc.stdin is not None and proc.stdout is not None
        stdin, stdout = proc.stdin, proc.stdout

        def send(text: str) -> None:
            stdin.write(text.encode() + b"\n")
            stdin.flush()

        peer = Peer(send, lambda _timeout: stdout.readline().decode())
        peer.call("hello", {"protocol": 1, "client": "e2e"})
        return peer

    yield start
    for proc in procs:
        if proc.stdin:
            proc.stdin.close()
        proc.wait(timeout=20)
    for server in servers:
        server.shutdown()
        server.server_close()


def test_history_after_compactions_shows_each_message_once(measured: Any, tmp_path: Path) -> None:
    """The kept tail a compaction carries over keeps its ids (agent 7df7ab755f), so a client that
    merged every `message.committed` by id and then reads `sessions.messages` holds each message once,
    in the order it was sent, with the content it was first stored with (a carried tool result is
    cut to a stub in the copy; history shows the original)."""
    work = tmp_path / "work"
    work.mkdir()
    turns = 8
    for n in range(turns):
        (work / f"f{n}.txt").write_text(f"line {n} of the file\n" * 800)
    steps = [step for n in range(turns) for step in (
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat f{n}.txt"}}]}, {"text": f"reply {n}"})]
    # No background review: its fork would take the scripted replies meant for the conversation.
    peer = measured(steps, "compression:\n  threshold_tokens: 20000\nmemory:\n  nudge_interval: 0\n"
                           "skills:\n  creation_nudge_interval: 0\n")
    peer.call("session.follow", {"session": "cmp"})
    for n in range(turns):
        peer.call("turn.send", {"session": "cmp", "request": f"cmp-{n}", "text": f"read f{n}.txt",
                                "create": {"cwd": str(work)}})
        assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    notices = [e["event"]["text"] for e in peer.events if e["event"]["kind"] == "notice"]
    assert any(text.startswith("Compacted") for text in notices), notices
    committed = {e["event"]["message"]["id"] for e in peer.events  # `turn.started` carries the stored user row
                 if e["event"]["kind"] in ("message.committed", "turn.started")}
    shown = _ids(peer, "cmp")
    assert len(shown) == len(set(shown)), "a message is shown twice"
    assert set(shown) == committed, "history and the stream disagree"
    assert [m for m in shown if m.startswith("cmp-")] == [f"cmp-{n}" for n in range(turns)]  # in order
    rows = peer.call("sessions.messages", {"session": "cmp", "limit": 500})["messages"]
    results = [m["parts"][0]["content"] for m in rows if m["role"] == "tool"]
    assert len(results) == turns and all(r.startswith('{"output": "line') for r in results)  # as first stored


def test_a_redirect_keeps_the_cut_replys_identity(stdio: Any) -> None:
    """Identity is carried: the reply a redirect cut is stored under the id its `message.started`
    announced, so a client merging by id retires the streamed copy instead of showing it twice."""
    peer, _log = stdio([{"text": "A slow answer that streams one word at a time for a while.", "chunk_delay": 0.3},
                        {"text": "Answer to the second."}])
    peer.call("session.follow", {"session": "rd"})
    peer.call("turn.send", {"session": "rd", "request": "rd-1", "text": "first", "create": {}})
    peer.until("text.delta")
    receipt = peer.call("turn.send", {"session": "rd", "request": "rd-2", "text": "second", "mode": "interrupt"})
    assert receipt["status"] == "redirected"
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    started = [e["event"]["message"] for e in peer.events if e["event"]["kind"] == "message.started"]
    committed = [e["event"]["message"]["id"] for e in peer.events if e["event"]["kind"] == "message.committed"
                 and e["event"]["message"]["role"] == "assistant"]
    assert len(started) == 2 and started == committed
    assert _ids(peer, "rd") == ["rd-1", started[0], "rd-2", started[1]]


def test_a_page_previews_a_long_tool_output_and_the_row_reads_whole(stdio: Any, tmp_path: Path) -> None:
    """`main`'s desktop asks pages with `tool_preview_chars=2048` (ff763deed2): a long terminal output comes
    back cut with its whole length beside it, `sessions.message` reads that row whole, the live
    `message.committed` was whole, and a page that does not ask sends it whole (`main` f41f44189a: the
    parameter's absence is no preview). A length outside 1..65536 is refused (main answers 422)."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "big.txt").write_text("a long line of the file\n" * 400)
    peer, _log = stdio([{"tool_calls": [{"name": "terminal", "arguments": {"command": "cat big.txt"}}]},
                        {"text": "Read it."}])
    peer.call("session.follow", {"session": "pv"})
    peer.call("turn.send", {"session": "pv", "request": "pv-1", "text": "read it", "create": {"cwd": str(work)}})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    live = next(e["event"]["message"] for e in peer.events
                if e["event"]["kind"] == "message.committed" and e["event"]["message"]["role"] == "tool")
    whole = live["parts"][0]["content"]
    assert len(whole) > 9000 and [part["kind"] for part in live["parts"]] == ["tool_result"]

    def tool(page: dict[str, Any]) -> dict[str, Any]:
        return next(m for m in page["messages"] if m["role"] == "tool")

    cut = tool(peer.call("sessions.messages", {"session": "pv", "tool_preview_chars": 2048}))
    part = cut["parts"][0]
    assert cut["parts"][1] == {"kind": "output_cut", "call": part["call"], "chars": len(whole),
                               "bytes": len(whole.encode())}
    assert part["content"].startswith('{"output":"a long line') and len(part["content"]) < 2300
    assert part["end"] == live["parts"][0]["end"] and part["is_error"] is False   # read from the whole row
    assert tool(peer.call("sessions.messages", {"session": "pv"}))["parts"] == live["parts"]
    assert peer.call("sessions.message", {"session": "pv", "message": cut["id"]}) == live
    refused = [peer.request("sessions.messages", {"session": "pv", "tool_preview_chars": wrong})
               for wrong in (0, 65537)]
    peer.pump(lambda: all(ident in peer.replies for ident in refused))
    assert [peer.replies.pop(ident)["error"]["data"]["kind"] for ident in refused] == ["invalid_params"] * 2
    missing = peer.request("sessions.message", {"session": "pv", "message": "nope"})
    peer.pump(lambda: missing in peer.replies)
    assert peer.replies.pop(missing)["error"]["data"]["kind"] == "not_found"
