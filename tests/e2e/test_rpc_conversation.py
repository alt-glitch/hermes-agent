"""A conversation through the real server, end to end: `python -m hermes.rpc` over stdio and over
WebSocket, a temp `HERMES_HOME`, `tests/e2e/fake_provider.py` as the model. What a client can
observe: event order and identity, the stored transcript, the provider's request count (a resent
request id runs nothing), interrupt, a queued follow-up, a disconnect mid-turn and the replay
from the client's cursor."""

import importlib.util
import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.waiting import until
from websockets.sync.client import ClientConnection, connect
from websockets.typing import Subprotocol

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_rpc", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)

Dial = Callable[[], tuple["Peer", ClientConnection]]
TOOL_TURN = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hello-from-tool"}}]},
             {"text": "The tool printed hello-from-tool."}]


class Peer:
    """One client connection: calls by id, events collected in arrival order."""

    def __init__(self, send: Callable[[str], None], recv: Callable[[float], str]) -> None:
        self._send, self._recv = send, recv
        self.next_id = 0
        self.events: list[dict[str, Any]] = []
        self.replies: dict[int, dict[str, Any]] = {}

    def request(self, method: str, params: dict[str, Any] | None = None) -> int:
        self.next_id += 1
        self._send(json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}}))
        return self.next_id

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> dict[str, Any]:
        ident = self.request(method, params)
        self.pump(lambda: ident in self.replies, timeout)
        reply = self.replies.pop(ident)
        assert "result" in reply, reply
        return reply["result"]

    def pump(self, done: Callable[[], bool], timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while not done():
            assert time.monotonic() < deadline, f"timed out; last events {self.kinds()[-5:]}"
            message = json.loads(self._recv(max(0.1, deadline - time.monotonic())))
            if message.get("method") == "event":
                self.events.append(message["params"])
            else:
                self.replies[message["id"]] = message

    def until(self, kind: str, timeout: float = 30, since: int | None = None) -> dict[str, Any]:
        """The first `kind` event after *since* (default: from now), waiting for it."""
        start = len(self.events) if since is None else since
        self.pump(lambda: any(e["event"]["kind"] == kind for e in self.events[start:]), timeout)
        return next(e for e in self.events[start:] if e["event"]["kind"] == kind)

    def kinds(self) -> list[str]:
        return [e["event"]["kind"] for e in self.events]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[Callable[[list[dict[str, Any]] | None], tuple[Path, Path]]]:
    servers = []

    def make(steps: list[dict[str, Any]] | None) -> tuple[Path, Path]:
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        if steps is None:  # restart just the RPC peer, retaining the live provider
            assert servers
            return home, log
        home.mkdir(exist_ok=True)
        server = fake_provider.serve(steps, log)
        servers.append(server)
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        return home, log

    yield make
    for server in servers:
        server.shutdown()
        server.server_close()


def environ(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    # Keep credentials and home-relative approval rules independent of where
    # pytest puts the working directory (which can be under the real HOME).
    user = home.parent / "user"
    user.mkdir(exist_ok=True)
    return env | {"HOME": str(user), "USERPROFILE": str(user), "HERMES_HOME": str(home), "TZ": "UTC", "NO_COLOR": "1"}


def chat_requests(log: Path) -> int:
    if not log.exists():
        return 0
    return sum(1 for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools"))


@pytest.fixture
def stdio(world: Any) -> Iterator[Callable[..., tuple[Peer, Path]]]:
    procs: list[subprocess.Popen[bytes]] = []

    def start(steps: list[dict[str, Any]] | None, client: str = "e2e") -> tuple[Peer, Path]:
        home, log = world(steps)
        proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environ(home), cwd=home)
        procs.append(proc)
        assert proc.stdin is not None and proc.stdout is not None
        stdin, stdout = proc.stdin, proc.stdout

        def send(text: str) -> None:
            stdin.write(text.encode() + b"\n")
            stdin.flush()

        lines: queue.Queue[bytes] = queue.Queue()
        # Read on a thread that ends with the server's stdout, so a wait for an event that never comes times
        # out (an assertion) instead of blocking in readline.
        threading.Thread(target=lambda: [lines.put(line) for line in iter(stdout.readline, b"")], daemon=True).start()

        def recv(timeout: float) -> str:
            try:
                return lines.get(timeout=timeout).decode()
            except queue.Empty:
                raise TimeoutError(f"nothing from the server for {timeout:.0f}s") from None

        peer = Peer(send, recv)
        peer.call("hello", {"protocol": 1, "client": client})
        return peer, log

    yield start
    for proc in procs:
        if proc.stdin:
            proc.stdin.close()
        proc.wait(timeout=10)


def test_a_tool_turn_streams_in_order_with_carried_ids_and_a_resend_runs_nothing(stdio: Any) -> None:
    peer, log = stdio(TOOL_TURN)
    peer.call("session.follow", {"session": "chat-1"})
    receipt = peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "Run echo.",
                                      "create": {"source": "tui"}})
    assert receipt["status"] == "started" and not receipt["duplicate"]
    finished = peer.until("turn.finished")["event"]
    assert finished["outcome"] == "answered" and finished["usage"]["api_calls"] == 2

    frames = peer.events
    assert [f["seq"] for f in frames] == list(range(0, len(frames)))  # reset at 0, then 1, 2, 3 ...
    events = [f["event"] for f in frames]
    started = next(e for e in events if e["kind"] == "turn.started")
    assert started["message"]["id"] == "req-1" and started["request"] == "req-1"
    committed = [e["message"] for e in events if e["kind"] == "message.committed"]
    assert [m["role"] for m in committed] == ["assistant", "tool", "assistant"]
    call = committed[0]["parts"][0]
    tool = next(e for e in events if e["kind"] == "tool.started")
    done = next(e for e in events if e["kind"] == "tool.finished")
    assert tool["call"] == call["call"] == done["call"] and done["result"] == committed[1]["id"]
    assert done["end"] == "succeeded" and done["is_error"] is False and done["duration_s"] >= 0  # §4's end, typed
    # how long a call ran: live from `started_at`, stored from the two rows' `created_at`
    assert committed[0]["created_at"] - 1 <= tool["started_at"] <= committed[1]["created_at"] + 1
    deltas = [e for e in events if e["kind"] == "text.delta" and e["message"] == committed[2]["id"]]
    assert "".join(d["text"] for d in deltas) == committed[2]["parts"][0]["text"] == "The tool printed hello-from-tool."
    assert [d["offset"] for d in deltas] == [sum(len(x["text"]) for x in deltas[:i]) for i in range(len(deltas))]

    stored = peer.call("sessions.messages", {"session": "chat-1"})["messages"]
    assert [m["id"] for m in stored] == ["req-1", *[m["id"] for m in committed]]
    listed = peer.call("sessions.list")["sessions"]
    assert [s["id"] for s in listed] == ["chat-1"] and listed[0]["source"] == "tui"

    again = peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "Run echo."})
    assert again == {"request": "req-1", "status": "done", "turn": None, "duplicate": True}
    reused = peer.request("turn.send", {"session": "chat-1", "request": "req-1", "text": "Something else."})
    peer.pump(lambda: reused in peer.replies)
    assert peer.replies[reused]["error"]["data"]["kind"] == "conflict"
    assert chat_requests(log) == 2


def test_interrupt_stops_the_turn_and_a_queued_follow_up_runs_next(stdio: Any) -> None:
    peer, _log = stdio([{"delay": 2.0, "text": "A long answer that never arrives."}, {"text": "Second answer."}])
    peer.call("session.follow", {"session": "chat-2"})
    first = peer.call("turn.send", {"session": "chat-2", "request": "a", "text": "first", "create": {}})
    peer.until("turn.started")
    mark = len(peer.events)
    queued = peer.call("turn.send", {"session": "chat-2", "request": "b", "text": "second", "mode": "queue"})
    assert queued["status"] == "queued"
    assert peer.until("queue.changed", since=mark)["event"]["queue"][0]["request"] == "b"
    assert peer.call("turn.interrupt", {"session": "chat-2"})["turn"] == first["turn"]
    assert peer.until("turn.finished")["event"]["outcome"] == "interrupted"
    second = peer.until("turn.started")["event"]
    assert second["request"] == "b"
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    assert "turn.stopping" in peer.kinds()
    assert not any(e["event"]["kind"] == "text.delta" and "never" in e["event"]["text"] for e in peer.events)
    stored = peer.call("sessions.messages", {"session": "chat-2"})["messages"]
    assert [m["id"] for m in stored if m["role"] == "user"] == ["a", "b"]


def test_a_late_stop_for_a_finished_turn_does_not_stop_the_queued_turn_after_it(stdio: Any) -> None:
    # Harness 24 (main a218e81c0d: "never cancel its successor"): Esc pressed as turn one ends reaches the
    # server once turn two, queued behind it, runs. The stop names turn one, so turn two answers.
    peer, _log = stdio([{"delay": 2.0, "text": "First answer."}, {"delay": 1.0, "text": "Second answer."}])
    peer.call("session.follow", {"session": "chat-late"})
    first = peer.call("turn.send", {"session": "chat-late", "request": "a", "text": "first", "create": {}})
    peer.until("turn.started")
    queued = peer.call("turn.send", {"session": "chat-late", "request": "b", "text": "second", "mode": "queue"})
    assert queued["status"] == "queued"
    mark = len(peer.events)

    def ev(kind: str, turn: str | None = None) -> list[dict[str, Any]]:
        seen = [e["event"] for e in peer.events[mark:] if e["event"]["kind"] == kind]
        return [e for e in seen if turn in (None, e.get("turn"))]

    peer.pump(lambda: bool(ev("turn.finished", first["turn"])) and bool(ev("turn.started")))
    assert ev("turn.finished", first["turn"])[0]["outcome"] == "answered"
    second = ev("turn.started")[0]
    assert second["request"] == "b" and second["turn"] != first["turn"]
    late = peer.call("turn.interrupt", {"session": "chat-late", "turn": first["turn"]})
    assert late["turn"] is None
    peer.pump(lambda: bool(ev("turn.finished", second["turn"])))
    assert ev("turn.finished", second["turn"])[0]["outcome"] == "answered"
    assert not ev("turn.stopping")
    stored = peer.call("sessions.messages", {"session": "chat-late"})["messages"]
    assert [p["text"] for m in stored if m["role"] == "assistant" for p in m["parts"] if p["kind"] == "text"] == [
        "First answer.",
        "Second answer.",
    ]


@pytest.fixture
def websocket(world: Any) -> Iterator[Callable[[list[dict[str, Any]]], tuple[Dial, Path]]]:
    procs: list[subprocess.Popen[bytes]] = []

    def start(steps: list[dict[str, Any]]) -> tuple[Dial, Path]:
        home, log = world(steps)
        proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--ws", "127.0.0.1:0"], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=environ(home), cwd=home)
        procs.append(proc)
        assert proc.stdout is not None
        ready = json.loads(proc.stdout.readline())

        def dial() -> tuple[Peer, ClientConnection]:
            protocols = [Subprotocol("hermes.wire.v1"), Subprotocol(f"hermes.token.{ready['token']}")]
            socket = connect(ready["url"], subprotocols=protocols, open_timeout=5)
            peer = Peer(socket.send, lambda timeout: str(socket.recv(timeout=timeout)))
            peer.call("hello", {"protocol": 1, "client": "e2e"})
            return peer, socket

        return dial, log

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=10)


def test_a_client_that_drops_mid_turn_resumes_from_its_cursor_with_nothing_lost_or_doubled(websocket: Any) -> None:
    dial, log = websocket([{"delay": 1.5, "text": "Written while you were away."}])
    peer, socket = dial()
    peer.call("session.follow", {"session": "chat-3"})
    peer.call("turn.send", {"session": "chat-3", "request": "q", "text": "hi", "create": {}})
    peer.until("turn.started")
    epoch, cursor = peer.events[-1]["epoch"], peer.events[-1]["seq"]
    seen = list(peer.events)
    socket.close()

    watcher, watcher_socket = dial()  # a second client watches the turn finish while the first is away
    watcher.call("session.follow", {"session": "chat-3", "epoch": epoch, "after": cursor})
    watcher.until("turn.finished", since=0)
    watcher_socket.close()

    back, back_socket = dial()
    back.call("session.follow", {"session": "chat-3", "epoch": epoch, "after": cursor})
    back.until("turn.finished", since=0)
    resumed = [f["seq"] for f in back.events]
    assert resumed == list(range(cursor + 1, cursor + 1 + len(resumed)))
    assert not set(resumed) & {f["seq"] for f in seen}
    text = "".join(f["event"]["text"] for f in seen + back.events if f["event"]["kind"] == "text.delta")
    assert text == "Written while you were away."

    stale, stale_socket = dial()
    stale.call("session.follow", {"session": "chat-3", "epoch": "another-process", "after": 3})
    reset = stale.events[0]
    assert reset["event"]["kind"] == "reset" and reset["event"]["state"]["turn"] is None
    assert reset["event"]["state"]["last_message"] == back.events[-2]["event"]["message"]["id"]
    for closing in (back_socket, stale_socket):
        closing.close()
    assert chat_requests(log) == 1


CLARIFY_TURN = [{"tool_calls": [{"name": "clarify", "arguments": {"questions": [
    {"question": "Which colour?", "choices": ["red", "blue"]}, {"question": "Why?"}]}}]},
    {"text": "Red it is."}]


def _requests(log: Path) -> list[dict[str, Any]]:
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools")]


def test_a_question_reaches_the_client_and_its_answer_reaches_the_model(stdio: Any) -> None:
    peer, log = stdio(CLARIFY_TURN)
    peer.call("session.follow", {"session": "chat-q"})
    peer.call("turn.send", {"session": "chat-q", "request": "q-1", "text": "Pick a colour.", "create": {}})
    prompt = peer.until("prompt.opened")["event"]["prompt"]
    assert prompt["kind"] == "clarify" and prompt["call"] == peer.until("tool.started", since=0)["event"]["call"]
    assert [(q["id"], q["question"], q["choices"]) for q in prompt["questions"]] == [
        ("q0", "Which colour?", ["red (Recommended)", "blue"]), ("q1", "Why?", [])]
    state = peer.call("session.follow", {"session": "chat-q", "epoch": "stale"})  # a late client sees it open
    assert state["head"] >= 1 and peer.events[-1]["event"]["state"]["prompts"][0]["id"] == prompt["id"]

    answer = {"kind": "clarify", "answers": {"q0": "red (Recommended)", "q1": None}}
    assert peer.call("turn.respond", {"session": "chat-q", "prompt": prompt["id"], "answer": answer})["accepted"]
    again = peer.call("turn.respond", {"session": "chat-q", "prompt": prompt["id"], "answer": answer})
    assert again == {"accepted": False, "closed": "answered", "reason": None}   # another answer won (harness 44)
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    closed = [e["event"] for e in peer.events if e["event"]["kind"] == "prompt.closed"]
    assert closed == [{"kind": "prompt.closed", "prompt": prompt["id"], "outcome": "answered", "reason": None}]

    result = json.loads(_requests(log)[1]["messages"][-1]["content"])
    assert [(r["status"], r["user_response"]) for r in result["responses"]] == [("answered", "red"), ("skipped", None)]


def test_an_interrupt_withdraws_the_open_question_and_the_tool_hears_it_was_cancelled(stdio: Any) -> None:
    peer, _log = stdio(CLARIFY_TURN[:1])
    peer.call("session.follow", {"session": "chat-w"})
    peer.call("turn.send", {"session": "chat-w", "request": "w-1", "text": "Ask me.", "create": {}})
    prompt = peer.until("prompt.opened")["event"]["prompt"]
    peer.call("turn.interrupt", {"session": "chat-w"})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "interrupted"
    closed = [e["event"] for e in peer.events if e["event"]["kind"] == "prompt.closed"]
    assert closed == [{"kind": "prompt.closed", "prompt": prompt["id"], "outcome": "withdrawn",
                       "reason": "turn_ended"}]  # why it went away, typed (§7)
    late = peer.call("turn.respond", {"session": "chat-w", "prompt": prompt["id"],
                                      "answer": {"kind": "clarify", "answers": {"q0": "red"}}})
    assert late == {"accepted": False, "closed": "withdrawn", "reason": "turn_ended"}
    rows = peer.call("sessions.messages", {"session": "chat-w"})["messages"]
    tool = next(m for m in rows if m["role"] == "tool")
    assert json.loads(tool["parts"][0]["content"])["outcome"] == "cancelled"


def test_two_servers_on_one_profile_never_run_two_turns_in_one_session(world: Any) -> None:
    """`formal/gateway_session` OneBusyOwner across processes: while one server runs a turn in a
    session, the other refuses a send to it as `busy` and admits nothing; once the turn ends (or its
    server dies) the other runs it, and the first server's next turn sees the rows the second wrote."""
    home, log = world([{"delay": 2.0, "text": "First, slowly."}, {"text": "Second, from B."},
                       {"text": "Third, back in A."}, {"chunk_delay": 0.2, "text": "Never finished. " * 40},
                       {"text": "Rescued."}])
    procs: list[subprocess.Popen[bytes]] = []

    def server() -> Peer:
        proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environ(home), cwd=home)
        procs.append(proc)
        assert proc.stdin is not None and proc.stdout is not None
        stdin, stdout = proc.stdin, proc.stdout

        def send(text: str) -> None:
            stdin.write(text.encode() + b"\n")
            stdin.flush()

        peer = Peer(send, lambda timeout: stdout.readline().decode())
        peer.call("hello", {"protocol": 1, "client": "e2e"})
        return peer

    def refused(peer: Peer, params: dict[str, Any]) -> dict[str, Any]:
        ident = peer.request("turn.send", params)
        peer.pump(lambda: ident in peer.replies)
        return peer.replies.pop(ident)["error"]

    try:
        a, b = server(), server()
        a.call("session.follow", {"session": "shared"})
        b.call("session.follow", {"session": "shared"})
        a.call("turn.send", {"session": "shared", "request": "a1", "text": "one", "create": {}})
        a.until("turn.started")
        error = refused(b, {"session": "shared", "request": "b1", "text": "two"})
        assert error["data"]["kind"] == "busy" and f"pid {procs[0].pid}" in error["message"]
        assert refused(b, {"session": "shared", "request": "b1", "text": "two", "create": {}})["data"]["kind"] == "busy"
        assert a.until("turn.finished")["event"]["outcome"] == "answered"

        assert b.call("turn.send", {"session": "shared", "request": "b1", "text": "two"})["status"] == "started"
        assert b.until("turn.finished")["event"]["outcome"] == "answered"
        a.call("turn.send", {"session": "shared", "request": "a2", "text": "three"})
        assert a.until("turn.finished", since=len(a.events))["event"]["outcome"] == "answered"
        sent = [m.get("content") for m in _requests(log)[2]["messages"]]
        assert sent[-3:] == ["two", "Second, from B.", "three"]  # A resumed what B wrote

        # The killed server must have consumed the fourth provider step. A turn may start
        # before the HTTP request goes out, leaving the slow reply for the recovery turn.
        mark = len(a.events)
        a.call("turn.send", {"session": "shared", "request": "a3", "text": "four"})
        a.until("text.delta", since=mark)
        assert refused(b, {"session": "shared", "request": "b2", "text": "five"})["data"]["kind"] == "busy"
        procs[0].kill()  # the holder dies mid-turn: the kernel frees its lease at once
        procs[0].wait(timeout=10)
        mark = len(b.events)
        assert b.call("turn.send", {"session": "shared", "request": "b2", "text": "five"})["status"] == "started"
        finished = b.until("turn.finished", since=mark)["event"]
        assert finished["outcome"] == "answered", (finished, [e["event"] for e in b.events[mark:]])
        history = b.call("sessions.messages", {"session": "shared"})["messages"]
        assert history[-1]["parts"][0]["text"] == "Rescued."
        users = [m["id"] for m in history if m["role"] == "user"]
        assert users == ["a1", "b1", "a2", "a3", "b2"]
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=10)


def test_a_steer_sent_during_a_tool_joins_the_running_turn_under_its_request_id(stdio: Any) -> None:
    peer, log = stdio([{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 1; echo slept"}}]},
                       {"text": "Done, and noted."}])
    peer.call("session.follow", {"session": "chat-s"})
    first = peer.call("turn.send", {"session": "chat-s", "request": "s-1", "text": "Sleep.", "create": {}})
    peer.until("tool.started")
    steered = peer.call("turn.send", {"session": "chat-s", "request": "s-2", "text": "Also say noted.",
                                      "mode": "steer"})
    assert steered["status"] == "steered"
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    assert [e["event"]["turn"] for e in peer.events if e["event"]["kind"] == "turn.started"] == [first["turn"]]
    committed = [e["event"]["message"] for e in peer.events if e["event"]["kind"] == "message.committed"]
    assert [m["role"] for m in committed] == ["assistant", "tool", "user", "assistant"]
    assert committed[2]["id"] == "s-2" and "Also say noted." in committed[2]["parts"][0]["text"]
    sent = _requests(log)[1]["messages"]
    assert sent[-1]["role"] == "user" and "Also say noted." in sent[-1]["content"]
    again = peer.call("turn.send", {"session": "chat-s", "request": "s-2", "text": "Also say noted.",
                                    "mode": "steer"})
    assert again["duplicate"] and chat_requests(log) == 2


def test_what_a_background_review_saved_reaches_the_clients_as_a_notice(stdio: Any) -> None:
    """`main` emits `review.summary` with the "💾 Self-improvement review: ..." line; here it is a
    `notice` on the conversation's stream, after the turn that started the review."""
    save = {"tool_calls": [{"name": "memory", "arguments": {"target": "user", "operations": [
        {"action": "add", "content": "Likes green tea."}]}}]}
    peer, log = stdio([{"text": "Noted."}, save, {"text": "Saved."}])
    home = log.parent / "home"
    with (home / "config.yaml").open("a") as config:
        config.write("memory:\n  nudge_interval: 1\nskills:\n  creation_nudge_interval: 0\n")
    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "I like green tea.",
                            "create": {"source": "tui"}})
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    notice = peer.until("notice", timeout=60, since=0)["event"]
    assert notice["level"] == "info" and notice["text"].startswith("💾 Self-improvement review: ")
    assert "Likes green tea." in (home / "memories" / "USER.md").read_text()


def test_sessions_query_finds_a_conversation_by_a_typed_prefix_with_offsets(stdio: Any) -> None:
    peer, _log = stdio(TOOL_TURN)
    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "Run echo.", "create": {"source": "tui"}})
    peer.until("turn.finished")
    page = peer.call("sessions.query", {"text": "ec"})  # "ec" of "echo", as typed so far
    assert page["used"] == "words" and page["next"] is None and page["took_ms"] >= 0
    [row] = page["rows"]
    match = row["match"]
    assert row["session"]["id"] == "chat-1" and row["live"] is False and match["hits"] >= 1
    assert [match["snippet"][r["start"]:r["end"]].lower() for r in match["ranges"]] == ["ec"]
    assert match["message"] in {m["id"] for m in peer.call("sessions.messages", {"session": "chat-1"})["messages"]}
    assert peer.call("sessions.query", {"filters": [{"kind": "sources", "names": ["telegram"]}]})["rows"] == []
    assert [r["session"]["id"] for r in peer.call("sessions.query", {"sort": "started", "limit": 1})["rows"]] == [
        "chat-1"]
    bad = peer.request("sessions.query", {"after": "bm90IGEgY3Vyc29y"})
    peer.pump(lambda: bad in peer.replies)
    assert peer.replies[bad]["error"]["data"]["kind"] == "invalid_params"


BACKGROUND_TURN = [
    {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo started; sleep 0.3; exit 3",
                                                      "background": True}},
                    {"name": "terminal", "arguments": {"command": "sleep 60", "background": True}}]},
    {"text": "Two jobs are running."}]


def test_a_background_process_reaches_the_stream_as_one_value_from_start_to_its_one_end(stdio: Any) -> None:
    """`plans/product.md` §5 on the wire: the value at start and at its end, exactly one terminal state per process;
    a person stops one (`Signalled`, `stopped_by: user`) and the list shows both as values."""
    peer, _log = stdio(BACKGROUND_TURN)
    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "Start two jobs.",
                            "create": {"source": "tui"}})
    peer.until("turn.finished")

    def changes() -> list[dict[str, Any]]:
        return [e["event"]["process"] for e in peer.events if e["event"]["kind"] == "process.changed"]
    started = [p for p in changes() if p["state"]["kind"] == "running"]
    calls = [e["event"]["call"] for e in peer.events if e["event"]["kind"] == "tool.started"]
    assert len(started) == 2 and len(calls) == 2
    assert sorted(p["started_by"]["call"] for p in started) == sorted(calls)  # each under the call that started it
    assert all(p["started_by"] == {"session": "chat-1", "turn": 1, "call": p["started_by"]["call"], "via": "terminal"}
               for p in started)
    quick, slow = sorted(started, key=lambda p: "sleep 60" in p["command"])
    peer.pump(lambda: any(p["id"] == quick["id"] and p["state"]["kind"] != "running" for p in changes()))
    stopped = peer.call("processes.stop", {"session": "chat-1", "process": slow["id"]})
    assert stopped["state"]["kind"] == "signalled" and stopped["state"]["stopped_by"] == "user"
    peer.pump(lambda: any(p["id"] == slow["id"] and p["state"]["kind"] != "running" for p in changes()))
    ends = {p["id"]: p["state"] for p in changes() if p["state"]["kind"] != "running"}
    assert [p["id"] for p in changes() if p["state"]["kind"] != "running"].count(quick["id"]) == 1
    assert ends[quick["id"]]["kind"] == "exited" and ends[quick["id"]]["code"] == 3
    listed = {p["id"]: p for p in peer.call("processes.list", {"session": "chat-1"})["processes"]}
    assert listed[quick["id"]]["state"] == ends[quick["id"]] and "started" in listed[quick["id"]]["output"]["tail"]
    assert listed[quick["id"]]["output"]["receipt"].endswith(f"{quick['id']}.json")
    assert listed[slow["id"]]["state"]["kind"] == "signalled"
    gone = peer.request("processes.stop", {"session": "chat-1", "process": "proc_000000000000"})
    peer.pump(lambda: gone in peer.replies)
    assert peer.replies[gone]["error"]["data"]["kind"] == "not_found"

    # A new server has no handles for these processes. Its list still agrees with the event and
    # repeated reads cannot queue another notification, adopt a PID or affect a different chat.
    fresh, _ = stdio([])
    fresh.call("session.follow", {"session": "chat-1"})
    for _ in range(2):
        restored = fresh.call("processes.list", {"session": "chat-1"})["processes"]
        assert restored == list(listed.values())
    assert fresh.call("processes.list", {"session": "another-chat"})["processes"] == []
    assert not any(e["event"]["kind"] == "process.changed" for e in fresh.events)
    gone = fresh.request("processes.stop", {"session": "chat-1", "process": slow["id"]})
    fresh.pump(lambda: gone in fresh.replies)
    assert fresh.replies[gone]["error"]["data"]["kind"] == "not_found"


DELEGATION_TURN = [  # the call runs in the background: the parent's next request and the child's race for 2 and 3
    {"tool_calls": [{"name": "delegate_task", "arguments": {"goal": "Count the files in the project"}}]},
    {"text": "There are 3 files."},
    {"text": "There are 3 files."}]


def test_a_delegation_reaches_the_stream_as_one_tree_from_queued_to_each_childs_one_end(stdio: Any) -> None:
    """`plans/product.md` §6 on the wire: `delegation.changed` carries the whole tree each time; the child goes
    queued, running, then exactly one end with its summary; `delegations.list` agrees. (The tool a running child
    shows: `tests/integration/test_agent_delegation_tree.py`.)"""
    peer, _log = stdio(DELEGATION_TURN)
    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "Delegate the count.",
                            "create": {"source": "tui"}})

    def trees() -> list[dict[str, Any]]:
        return [e["event"]["delegation"] for e in peer.events if e["event"]["kind"] == "delegation.changed"]
    peer.pump(lambda: any(t["children"][0]["state"]["kind"] not in ("queued", "running") for t in trees()))
    states = [t["children"][0]["state"] for t in trees()]
    kinds = [s["kind"] for s in states]
    assert kinds[0] == "queued" and "running" in kinds and kinds.count("succeeded") == 1 and kinds[-1] == "succeeded"
    assert kinds.index("running") < kinds.index("succeeded")
    tree = trees()[-1]
    child = tree["children"][0]
    assert tree["parent"] == "chat-1" and tree["id"].startswith("deleg_") and len(tree["children"]) == 1
    assert tree["mode"] == "background"
    assert child["goal"] == "Count the files in the project" and child["index"] == 0
    assert child["subagent"].startswith("sa-") and child["session"] and child["session"] != "chat-1"
    assert child["state"]["summary"] == "There are 3 files." and child["state"]["duration_s"] >= 0
    assert {t["id"] for t in trees()} == {tree["id"]}
    peer.until("turn.finished", since=0)
    assert peer.call("delegations.list", {"session": "chat-1"})["delegations"] == [trees()[-1]]
    fresh, _ = stdio([])
    fresh.call("session.follow", {"session": "chat-1"})
    for _ in range(2):
        assert fresh.call("delegations.list", {"session": "chat-1"})["delegations"] == [tree]
    assert fresh.call("delegations.list", {"session": "another-chat"})["delegations"] == []
    assert not any(e["event"]["kind"] == "delegation.changed" for e in fresh.events)
    history = fresh.call("sessions.messages", {"session": child["session"]})["messages"]
    assert history[-1]["parts"][0]["text"] == child["state"]["summary"]


def _delegate(goal: str) -> dict[str, Any]:
    return {"tool_calls": [{"name": "delegate_task", "arguments": {"goal": goal}}]}


NESTED_TURN = [  # each agent's steps keyed by its brief: the parent and its children run at once
    {"when": "Map the project", **_delegate("Survey alpha")},
    {"when": "Survey alpha", **_delegate("Survey beta")},
    {"when": "Survey beta", **_delegate("Survey gamma")},
    {"when": "Survey gamma", "text": "Gamma holds 3 files."},
    {"when": "Survey beta", "text": "Beta is done."},
    {"when": "Survey alpha", "text": "Alpha is done."},
    {"when": "Map the project", "text": "The survey runs in the background."}]


def test_a_childs_own_delegations_reach_the_watched_conversation_three_levels_deep(world: Any, stdio: Any) -> None:
    """With `delegation.max_spawn_depth: 3` a child delegates and so does its child: the conversation a person
    watches gets every level's tree on its own stream, each joined to the level above by `parent` (the child that
    delegated), and `delegations.list` (live, then from the ledger on a fresh server) returns all three."""
    home, _log = world(NESTED_TURN)
    with (home / "config.yaml").open("a") as config:
        config.write("delegation:\n  max_spawn_depth: 3\n")
    peer, _ = stdio(None)
    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "Map the project.",
                            "create": {"source": "tui"}})

    def latest() -> dict[str, dict[str, Any]]:
        trees: dict[str, dict[str, Any]] = {}
        for e in peer.events:
            if e["event"]["kind"] == "delegation.changed":
                trees[e["event"]["delegation"]["id"]] = e["event"]["delegation"]
        return trees

    def settled() -> bool:
        trees = latest().values()
        return len(trees) == 3 and all(c["state"]["kind"] == "succeeded" for t in trees for c in t["children"])
    peer.pump(settled, timeout=90)
    by_parent = {t["parent"]: t for t in latest().values()}
    top = by_parent["chat-1"]
    middle = by_parent[top["children"][0]["session"]]
    bottom = by_parent[middle["children"][0]["session"]]
    assert [t["children"][0]["goal"] for t in (top, middle, bottom)] == ["Survey alpha", "Survey beta", "Survey gamma"]
    assert [t["children"][0]["state"]["summary"] for t in (top, middle, bottom)] == [
        "Alpha is done.", "Beta is done.", "Gamma holds 3 files."]
    assert (top["mode"], middle["mode"], bottom["mode"]) == ("background", "sync", "sync")
    peer.until("turn.finished", since=0)
    ids = {t["id"] for t in (top, middle, bottom)}
    assert {t["id"] for t in peer.call("delegations.list", {"session": "chat-1"})["delegations"]} == ids
    fresh, _ = stdio(None)
    stored = fresh.call("delegations.list", {"session": "chat-1"})["delegations"]
    assert {t["id"] for t in stored} == ids
    assert {t["id"]: t["children"][0]["state"]["kind"] for t in stored} == dict.fromkeys(ids, "succeeded")
    # Each tree names the delegate_task call that made it, live and stored, so a reopened chat draws it there.
    calls = [p["call"] for m in fresh.call("sessions.messages", {"session": "chat-1"})["messages"]
             for p in m["parts"] if p["kind"] == "tool_call"]
    assert calls and top["call"] == calls[0]
    assert {t["id"]: t["call"] for t in stored} == {t["id"]: t["call"] for t in (top, middle, bottom)}
    assert all(t["call"] for t in stored)


@pytest.mark.parametrize("action", ["stop", "steer"])
def test_control_names_the_live_child_in_the_owning_chat(stdio: Any, action: str) -> None:
    # The parent and its child race for the second and third model requests.
    pause = {"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 2"}}]}
    peer, log = stdio([DELEGATION_TURN[0], pause, pause, *[{"text": "Finished."}] * 3])
    peer.call("session.follow", {"session": "owner"})
    peer.call("turn.send", {"session": "owner", "request": "req-1", "text": "Delegate the count.",
                            "create": {"source": "tui"}})

    def latest() -> dict[str, Any]:
        return next((e["event"]["delegation"] for e in reversed(peer.events)
                     if e["event"]["kind"] == "delegation.changed"), {})

    peer.pump(lambda: bool(latest()) and latest()["children"][0]["state"].get("activity") == "terminal")
    command = {"kind": "stop"} if action == "stop" else {"kind": "steer", "message": "Check the totals too."}
    target = {"session": "owner", "delegation": latest()["id"], "subagent": latest()["children"][0]["subagent"],
              "action": command, "request": "child-1"}
    for wrong in ("session", "delegation", "subagent"):
        assert not peer.call("delegations.control", {**target, wrong: "other"})["accepted"]
    for _ in range(2):
        assert peer.call("delegations.control", target)["accepted"]
    peer.pump(lambda: latest()["children"][0]["state"]["kind"] not in ("queued", "running"))
    assert latest()["children"][0]["state"]["kind"] == ("interrupted" if action == "stop" else "succeeded")
    if action == "stop":
        assert latest()["children"][0]["state"]["by"] == "user"   # a person stopped it, not its parent (R3)
    assert latest()["children"][0]["tokens"]["calls"] >= 1   # what its model calls used (R4)
    assert peer.call("delegations.control", target)["accepted"]  # the receipt survives child completion
    assert not peer.call("delegations.control", {**target, "request": "child-2"})["accepted"]
    if action == "steer":
        requests = [json.loads(line)["body"] for line in log.read_text().splitlines()]
        messages = [body["messages"] for body in requests if "Check the totals too." in str(body["messages"])]
        assert messages and all(str(rows).count("Check the totals too.") == 1 for rows in messages)


def test_a_refused_tool_stays_refused_in_history_on_a_fresh_server(stdio: Any) -> None:
    """A refusal followed by a successful retry must not turn into two successes on reload."""
    missing = {"tool_calls": [{"name": "unavailable_tool", "arguments": {}}]}
    peer, log = stdio([missing, *TOOL_TURN])
    peer.call("session.follow", {"session": "retry"})
    peer.call("turn.send", {"session": "retry", "request": "ask", "text": "Try it.", "create": {}})
    peer.until("turn.finished")
    events = [frame["event"] for frame in peer.events]
    finished = [event for event in events if event["kind"] == "tool.finished"]
    assert [event["end"] for event in finished] == ["refused", "succeeded"]
    assert [event["refused_by"] for event in finished] == ["unknown_tool", None]
    stored = [event["message"] for event in events if event["kind"] == "message.committed"
              and event["message"]["role"] == "tool"]
    fresh, _ = stdio([])
    history = fresh.call("sessions.messages", {"session": "retry"})["messages"]
    assert [message for message in history if message["role"] == "tool"] == stored
    assert [message["id"] for message in stored] == [event["result"] for event in finished]
    assert [message["parts"][0]["is_error"] for message in stored] == [True, False]
    assert [message["parts"][0]["end"] for message in stored] == [event["end"] for event in finished]
    assert chat_requests(log) == 3
    fresh.call("sessions.branch", {"session": "retry", "request": "copy", "new_session": "branch"})
    copied = fresh.call("sessions.messages", {"session": "branch"})["messages"]
    assert [m["parts"] for m in copied if m["role"] == "tool"] == [m["parts"] for m in stored]


def test_slash_skills_are_user_context_for_the_model_but_plain_commands_in_history(stdio: Any, tmp_path: Path) -> None:
    home = tmp_path / "home"
    for name in ("log-daily", "日本語"):
        skill = home / "skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(f"---\nname: {name}\ndescription: A test skill\n---\n\n"
                                        f"# {name}\n\nInclude ID ${{HERMES_SESSION_ID}} from ${{HERMES_SKILL_DIR}}.")
    peer, log = stdio([{"text": "Done."}, {"text": "Again."}])
    session = "chat-skills"
    peer.call("session.follow", {"session": session})
    line = "/log-daily /日本語 today's report"
    send = {"session": session, "request": "skill-1", "text": line, "skill": True, "create": {}}
    peer.call("turn.send", send)
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    assert peer.call("turn.send", send)["duplicate"] is True
    first = _requests(log)[0]["messages"]
    user = next(row for row in first if row["role"] == "user")
    for name in ("log-daily", "日本語"):
        assert f"Include ID {session} from {home / 'skills' / name}" in user["content"]
    assert line in user["content"]
    assert not any("Include ID chat-skills" in str(row) for row in first if row["role"] == "system")
    mark = len(peer.events)
    peer.call("commands.run", {"session": session, "request": "skill-2", "line": "/log-daily again"})
    assert peer.until("turn.finished", since=mark)["event"]["outcome"] == "answered"
    assert len(_requests(log)) == 2
    last = [row for row in _requests(log)[1]["messages"] if row["role"] == "user"][-1]
    assert "Include ID chat-skills" in last["content"]
    assert "/log-daily again" in last["content"]
    saved = peer.call("sessions.messages", {"session": session})["messages"]
    assert [m["parts"][0]["text"] for m in saved if m["role"] == "user"] == [line, "/log-daily again"]


def test_an_explicit_skill_with_a_builtin_name_keeps_plain_command_history(stdio: Any, tmp_path: Path) -> None:
    folder = tmp_path / "home/skills/help"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: help\ndescription: Guide\n---\n\nRead the house style.")
    peer, log = stdio([{"text": "Done."}])
    commands = peer.call("commands.list")["commands"]
    assert [row["category"] for row in commands if row["name"] == "skill"] == ["Skills"]
    assert all(row["name"] != "help" for row in commands if row["category"] == "Skills")
    session = "chat-shadow"
    line = "/skill help my report"
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": "guide", "text": line, "skill": True, "create": {}})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    request, = _requests(log)
    user = next(row for row in request["messages"] if row["role"] == "user")
    assert user["content"].count("Read the house style.") == 1 and line in user["content"]
    rows = peer.call("sessions.messages", {"session": session})["messages"]
    assert [row["parts"][0]["text"] for row in rows if row["role"] == "user"] == [line]


def test_protected_file_prompt_accepts_only_offered_choices(stdio: Any, tmp_path: Path) -> None:
    paths = [tmp_path / "first/AGENTS.md", tmp_path / "second/AGENTS.md"]
    steps = [{"tool_calls": [{"name": "write_file", "arguments": {"path": str(path), "content": "proposed"}}]}
             for path in paths]
    peer, _log = stdio([*steps, {"text": "Reviewed both."}])
    session = "chat-protected"
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": "edit", "text": "Update guidance.", "create": {}})
    first = peer.until("prompt.opened", since=0)["event"]["prompt"]
    assert first["kind"] == "approval" and first["choices"] == ["once", "deny"]
    request = {"session": session, "prompt": first["id"]}
    for choice in ("session", "always"):
        answer = {"kind": "approval", "decision": choice}
        ident = peer.request("turn.respond", {**request, "answer": answer})
        peer.pump(lambda ident=ident: ident in peer.replies)
        reply = peer.replies.pop(ident)
        assert "error" in reply, reply
        assert reply["error"]["data"] == {"kind": "invalid_params", "path": "$.answer.decision"}
        assert not paths[0].exists() and "prompt.closed" not in peer.kinds()
    start = len(peer.events)
    answer = {"kind": "approval", "decision": "once"}
    assert peer.call("turn.respond", {**request, "answer": answer})["accepted"]
    second = peer.until("prompt.opened", since=start)["event"]["prompt"]
    assert paths[0].read_text() == "proposed" and second["id"] != first["id"]
    assert second["choices"] == ["once", "deny"]
    answer = {"kind": "approval", "decision": "deny"}
    assert peer.call("turn.respond", {"session": session, "prompt": second["id"], "answer": answer})["accepted"]
    assert peer.until("turn.finished", since=start)["event"]["outcome"] == "answered"
    assert not paths[1].exists()


def test_memory_approval_toggled_in_chat_prompts_for_each_new_edit(stdio: Any) -> None:
    steps = [{"tool_calls": [{"name": "memory", "arguments": {"target": "user", "operations": [
        {"action": "add", "content": text}]}}]} for text in ("Likes tea.", "Likes coffee.")]
    peer, log = stdio([{"text": "Ready."}, *steps, {"text": "Reviewed both."}])
    path = log.parent / "home/memories/USER.md"
    session = "chat-memory"
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": "first", "text": "Start.", "create": {}})
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"
    toggle = peer.call("commands.run", {"session": session, "request": "gate", "line": "/memory approval on"})
    assert "set to 'on'" in toggle["output"]
    start = len(peer.events)
    peer.call("turn.send", {"session": session, "request": "second", "text": "Save my preferences."})
    first = peer.until("prompt.opened", since=start)["event"]["prompt"]
    assert first["choices"] == ["once", "deny"] and "Likes tea." in first["detail"]
    assert not path.exists() or not path.read_text().strip()
    start = len(peer.events)
    answer = {"kind": "approval", "decision": "once"}
    assert peer.call("turn.respond", {"session": session, "prompt": first["id"], "answer": answer})["accepted"]
    second = peer.until("prompt.opened", since=start)["event"]["prompt"]
    assert second["id"] != first["id"] and "Likes coffee." in second["detail"]
    assert path.read_text().strip() == "Likes tea."
    answer = {"kind": "approval", "decision": "deny"}
    assert peer.call("turn.respond", {"session": session, "prompt": second["id"], "answer": answer})["accepted"]
    assert peer.until("turn.finished", since=start)["event"]["outcome"] == "answered"
    assert path.read_text().strip() == "Likes tea."


def test_a_waiting_skill_cannot_change_and_does_not_block_the_next_request(stdio: Any, tmp_path: Path) -> None:
    folder = tmp_path / "home/skills/guide"
    folder.mkdir(parents=True)
    path = folder / "SKILL.md"
    source = "---\nname: guide\ndescription: Guide\n---\n\nWalk west."
    path.write_text(source)
    peer, log = stdio([*CLARIFY_TURN, {"text": "Continuing."}, {"text": "Unexpected."}])
    session = "chat-skill-queue"
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": "hold", "text": "Choose.", "create": {}})
    prompt = peer.until("prompt.opened", since=0)["event"]["prompt"]
    queued = {"session": session, "request": "plan", "text": "/guide next", "skill": True}
    assert peer.call("turn.send", queued)["status"] == "queued"
    from hermes.store.admissions import Admissions
    from hermes.store.sessions import open_state

    db = open_state(tmp_path / "home")
    try:
        admission = Admissions(db).find(session, "plan")
        assert admission and admission.skill_revision and "skill_revision" not in admission.payload
    finally:
        db.close()
    path.write_text(source.replace("west", "east"))
    assert peer.call("turn.send", queued)["duplicate"]
    later = {"session": session, "request": "after", "text": "Continue."}
    assert peer.call("turn.send", later)["status"] == "queued"
    answer = {"kind": "clarify", "answers": {"q0": "red (Recommended)", "q1": None}}
    assert peer.call("turn.respond", {"session": session, "prompt": prompt["id"], "answer": answer})["accepted"]
    peer.pump(lambda: peer.kinds().count("turn.finished") == 3)
    finished = [e["event"] for e in peer.events if e["event"]["kind"] == "turn.finished"]
    assert [(e["request"], e["outcome"]) for e in finished] == [
        ("hold", "answered"), ("plan", "failed"), ("after", "answered")]
    assert "resend" in finished[1]["error"].lower()
    assert peer.call("turn.send", queued)["duplicate"]
    assert chat_requests(log) == 3 and "Walk east." not in str(_requests(log))
    saved = peer.call("sessions.messages", {"session": session})["messages"]
    assert [m["id"] for m in saved if m["role"] == "user"] == ["hold", "after"]


@pytest.mark.parametrize("state", ["legacy", "edited", "verified"])
def test_recovery_never_guesses_a_skill_target(world: Any, state: str) -> None:
    from tests.integration.test_rpc_settings import Client

    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.slash.skills import skill_revision
    from hermes.store.admissions import Admissions, Intent, Status
    from hermes.store.sessions import open_state
    from hermes.tools import ConversationState, ToolContext

    home, log = world([{"text": "Ready."}, {"text": "Resumed."}, {"text": "Unexpected."}])
    path = home / "skills/guide/SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: guide\ndescription: Guide\n---\n\nOnly exists now.")
    session = "chat-legacy-skill"
    client = Client(home)
    db = open_state(home)
    ledger = Admissions(db)

    def finished(request: str) -> str | None:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            row = ledger.find(session, request)
            if row and row.status is Status.TERMINAL:
                return row.outcome
            time.sleep(0.02)
        raise AssertionError(f"Timed out waiting for {request}")

    try:
        try:
            client.ok("turn.send", {"session": session, "request": "start", "text": "Start.", "create": {}})
            assert finished("start") == "answered"
        finally:
            client.close()
        # The older admission format records a skill request, but no record of which source won.
        payload = {"text": "/guide later", "skill": True, "attachments": []}
        ctx = ToolContext(Home.at(home), home, environ(home), Config({}), session, "desktop", ConversationState())
        revision = skill_revision("/guide later", ctx) if state != "legacy" else None
        ledger.queue(session, "legacy", Intent.QUEUE, payload, skill_revision=revision)
        if state == "edited":
            path.write_text(path.read_text().replace("Only exists now.", "Different bytes."))
        ledger.queue(session, "after", Intent.QUEUE, {"text": "Continue.", "attachments": []})
        client = Client(home)
        try:
            assert finished("after") == "answered"
            assert finished("legacy") == ("answered" if state == "verified" else "failed")
            assert client.ok("turn.send", {"session": session, "request": "legacy", **payload})["duplicate"]
            assert chat_requests(log) == (3 if state == "verified" else 2)
            assert "Different bytes." not in str(_requests(log))
            assert ("Only exists now." in str(_requests(log))) == (state == "verified")
        finally:
            client.close()
    finally:
        db.close()


def test_a_grandchild_is_stopped_from_the_watched_conversation(world: Any, stdio: Any) -> None:
    """The agents panel offers stop on every level it shows: `delegations.control` on the watched conversation
    reaches a grandchild through the running child that delegated it, and the grandchild ends interrupted."""
    home, _log = world([
        {"when": "Map the project", **_delegate("Survey alpha")},
        {"when": "Survey alpha", **_delegate("Survey beta")},
        {"when": "Survey beta", "tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 30"}}]},
        {"when": "Survey alpha", "text": "Alpha is done."},
        {"when": "Map the project", "text": "The survey runs in the background."}])
    with (home / "config.yaml").open("a") as config:
        config.write("delegation:\n  max_spawn_depth: 2\n")
    peer, _ = stdio(None)
    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "Map the project.",
                            "create": {"source": "tui"}})

    def beta() -> tuple[str, dict[str, Any]] | None:
        for e in reversed(peer.events):
            tree = e["event"].get("delegation") if e["event"]["kind"] == "delegation.changed" else None
            if tree and tree["parent"] != "chat-1" and tree["children"][0]["goal"] == "Survey beta":
                return tree["id"], tree["children"][0]
        return None
    peer.pump(lambda: (found := beta()) is not None and found[1]["state"].get("activity") == "terminal", timeout=90)
    found = beta()
    assert found is not None
    target = {"session": "chat-1", "delegation": found[0], "subagent": found[1]["subagent"],
              "action": {"kind": "stop"}, "request": "stop-beta"}
    assert peer.call("delegations.control", target)["accepted"]
    peer.pump(lambda: (now := beta()) is not None and now[1]["state"]["kind"] == "interrupted", timeout=60)
    stopped = beta()
    assert stopped is not None and stopped[1]["state"]["by"] == "user"   # a person, from two levels up
    assert peer.call("delegations.control", target)["accepted"]  # the receipt is kept at the watched level
    assert not peer.call("delegations.control", {**target, "request": "stop-again"})["accepted"]


def test_find_answers_inside_one_conversation_newest_first_with_its_words_lit(stdio: Any) -> None:
    """`sessions.find` (the terminal's Ctrl+F): every message of the conversation the words match, newest first,
    each with one line around the match and the matched characters as offsets; a word being typed matches as a
    prefix, three characters or more inside a word; another conversation's messages are never answered."""
    peer, _log = stdio([{"text": "Zebras sleep standing up."}, {"text": "Penguins huddle for warmth."},
                        {"text": "Nothing about animals here."}])
    for session, request, text in (("chat-1", "r1", "Tell me about zebra habits."),
                                   ("chat-1", "r2", "And penguins? Compare with the zebra."),
                                   ("chat-2", "r3", "zebra in another chat")):
        since = len(peer.events)
        peer.call("session.follow", {"session": session})
        peer.call("turn.send", {"session": session, "request": request, "text": text, "create": {"source": "tui"}})
        peer.until("turn.finished", since=since)

    found = peer.call("sessions.find", {"session": "chat-1", "text": "zebra"})
    assert [h["role"] for h in found["hits"]] == ["user", "assistant", "user"] and found["more"] is False
    assert [h["snippet"] for h in found["hits"]] == [
        "And penguins? Compare with the zebra.", "Zebras sleep standing up.", "Tell me about zebra habits."]
    for hit in found["hits"]:
        assert all(hit["snippet"][r["start"]:r["end"]].lower() == "zebra" for r in hit["ranges"]) and hit["ranges"]
    history = peer.call("sessions.messages", {"session": "chat-1"})["messages"]
    assert {h["message"] for h in found["hits"]} <= {m["id"] for m in history}
    assert [h["snippet"] for h in peer.call("sessions.find", {"session": "chat-1", "text": "pengu"})["hits"]] == [
        "Penguins huddle for warmth.", "And penguins? Compare with the zebra."]
    assert [h["snippet"] for h in peer.call("sessions.find", {"session": "chat-1", "text": "uddl"})["hits"]] == [
        "Penguins huddle for warmth."]
    assert peer.call("sessions.find", {"session": "chat-1", "text": "  "})["hits"] == []
    limited = peer.call("sessions.find", {"session": "chat-1", "text": "zebra", "limit": 2})
    assert len(limited["hits"]) == 2 and limited["more"] is True


def test_find_shows_a_tool_call_it_matched_as_the_call_not_the_providers_json(stdio: Any) -> None:
    """A word that only a tool call's arguments hold finds the assistant row that made the call, and its line reads
    as the call (the tool, then what it was given), never the stored JSON (designer round 2 #21: Ctrl+F showed
    `"{\\"command\\": \\"echo checking…`). The session list's full-text search cuts its lines the same way."""
    peer, _log = stdio([{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo checking the ledger"}}]},
                        {"text": "Done."}])
    since = len(peer.events)
    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "r1", "text": "Look at it.", "create": {"source": "tui"}})
    peer.until("turn.finished", since=since)

    [hit] = peer.call("sessions.find", {"session": "chat-1", "text": "ledger"})["hits"]
    assert hit["role"] == "assistant" and hit["snippet"] == "terminal echo checking the ledger"
    assert [hit["snippet"][r["start"]:r["end"]] for r in hit["ranges"]] == ["ledger"]
    [row] = peer.call("sessions.query", {"text": "ledger"})["rows"]
    assert row["match"]["snippet"] == "terminal echo checking the ledger"


def test_shell_exec_runs_a_typed_command_and_refuses_a_dangerous_one(stdio: Any, tmp_path: Path) -> None:
    """The terminal's `!command` (`main`'s TUI gateway `shell.exec`): a shell in the given directory, its output
    and exit code with secrets masked; a command the dangerous-command rules flag is refused with the rule's
    description and never runs; the child does not see the credentials the server holds."""
    peer, _log = stdio([])
    work = tmp_path / "work"
    work.mkdir()
    key = "sk-proj-" + "Q7f2" * 10
    ran = peer.call("shell.exec", {"command": f"pwd; echo {key}; echo oops 1>&2; echo \"key=$OPENAI_API_KEY\"; exit 3",
                                   "cwd": str(work)})["outcome"]
    assert ran["kind"] == "ran" and ran["code"] == 3 and ran["stderr"] == "oops\n"
    lines = ran["stdout"].splitlines()
    assert lines[0] == str(work) and key not in ran["stdout"] and lines[2] == "key="
    (work / "build").mkdir()
    refused = peer.call("shell.exec", {"command": "rm -rf build", "cwd": str(work)})["outcome"]
    assert refused == {"kind": "refused", "reason": "recursive delete", "hardline": False}
    assert (work / "build").is_dir()
    hard = peer.call("shell.exec", {"command": "rm -rf /", "cwd": str(work)})["outcome"]
    assert hard["kind"] == "refused" and hard["hardline"] is True
    gone = peer.request("shell.exec", {"command": "true", "cwd": str(tmp_path / "missing")})
    peer.pump(lambda: gone in peer.replies)
    assert peer.replies[gone]["error"]["data"]["path"] == "$.cwd"


def test_the_terminal_reads_its_words_in_the_profiles_language(world: Any, stdio: Any) -> None:
    """`i18n.catalog {surface: tui}`: `main`'s TUI pack for `display.language` (an alias names its catalog), empty
    in English, whose words the client carries."""
    home, _log = world([])
    peer, _ = stdio(None)
    assert peer.call("i18n.catalog", {"surface": "tui"}) == {"lang": "en", "messages": {}}
    with (home / "config.yaml").open("a") as config:
        config.write("display:\n  language: german\n")
    german = peer.call("i18n.catalog", {"surface": "tui"})
    assert german["lang"] == "de" and german["messages"]["help.hotkeys"] == "Tastenkürzel"
    assert len(german["messages"]) > 1000


def test_skin_get_answers_the_profiles_skin_its_own_yaml_first(world: Any, stdio: Any) -> None:
    """`skin.get` (`main`'s `skin.changed` payload): the default look, a built-in named by `display.skin`, and a
    profile's own `skins/<name>.yaml` (its `dark_colors` too) over the built-ins."""
    home, _log = world([])
    peer, _ = stdio(None)
    plain = peer.call("skin.get")
    assert plain["name"] == "default" and plain["dark_colors"] == {}
    with (home / "config.yaml").open("a") as config:
        config.write("display:\n  skin: ares\n")
    ares = peer.call("skin.get")
    assert ares["name"] == "ares" and ares["colors"]["ui_accent"] == "#DD4A3A"
    assert ares["branding"]["prompt_symbol"] == "⚔"
    (home / "skins").mkdir()
    (home / "skins" / "ares.yaml").write_text("name: ares\ncolors:\n  ui_accent: '#123456'\n"
                                               "dark_colors:\n  ui_accent: '#654321'\n")
    mine = peer.call("skin.get")
    assert mine["colors"]["ui_accent"] == "#123456" and mine["dark_colors"] == {"ui_accent": "#654321"}


FAKE_AUDIO = Path(__file__).parent / "fake_audio"


def test_voice_record_transcribes_one_take_and_stop_ends_a_long_one(world: Any, stdio: Any, monkeypatch: Any) -> None:
    """`voice.record` (`main`'s TUI push-to-talk): a take on this machine's microphone (a stand-in PortAudio)
    ends at silence and answers with what the profile's transcription provider heard; `stop` ends a take that
    would go on; a second take while one runs is busy; silence answers `silent`; no provider fails in words.
    The take's samples are numpy arrays (the audio-io extra); only PortAudio is the stand-in."""
    pytest.importorskip("numpy", reason="the audio-io extra is not installed")
    home, _log = world([])
    (home / "words").write_text("turn on the lights")
    with (home / "config.yaml").open("a") as config:
        config.write("voice:\n  beep_enabled: false\n  silence_duration: 0.3\n  max_recording_seconds: 3\n"
                     f"stt:\n  provider: scripted\n  providers:\n    scripted:\n      command: cat '{home}/words'\n")
    monkeypatch.setenv("PYTHONPATH", str(FAKE_AUDIO))
    monkeypatch.setenv("FAKE_MICROPHONE", "speech")
    peer, _ = stdio(None)
    assert peer.call("voice.record", {"action": "start"}, timeout=60)["outcome"] == {"kind": "heard",
                                                                                     "text": "turn on the lights"}
    assert peer.call("voice.record", {"action": "stop"})["outcome"] == {"kind": "stopped", "running": False}

    # The long take runs until Stop, not the 3 s cap, so the second start meets it running however slow the host
    # (a batch at load 60 read the second start after a capped take had ended: `heard`, not `busy`).
    config_file = home / "config.yaml"
    config_file.write_text(config_file.read_text().replace("max_recording_seconds: 3", "max_recording_seconds: 600"))
    monkeypatch.setenv("FAKE_MICROPHONE", "forever")
    spoke = home / "spoke"
    monkeypatch.setenv("FAKE_MICROPHONE_SPOKE", str(spoke))
    forever, _ = stdio(None)
    take = forever.request("voice.record", {"action": "start"})
    second = forever.request("voice.record", {"action": "start"})
    forever.pump(lambda: second in forever.replies, timeout=60)
    assert forever.replies[second]["result"]["outcome"] == {"kind": "busy"}
    until(spoke.exists, timeout=60)   # the take has voice to transcribe (a shuffled run stopped it at the open)
    assert forever.call("voice.record", {"action": "stop"})["outcome"] == {"kind": "stopped", "running": True}
    forever.pump(lambda: take in forever.replies, timeout=60)
    assert forever.replies[take]["result"]["outcome"] == {"kind": "heard", "text": "turn on the lights"}

    config_file.write_text(config_file.read_text().replace("max_recording_seconds: 600", "max_recording_seconds: 3"))
    monkeypatch.setenv("FAKE_MICROPHONE", "silence")
    quiet, _ = stdio(None)
    assert quiet.call("voice.record", {"action": "start"}, timeout=60)["outcome"] == {"kind": "silent"}
    config_file.write_text(config_file.read_text().replace("provider: scripted", "provider: none"))
    failed = quiet.call("voice.record", {"action": "start"}, timeout=60)["outcome"]
    assert failed["kind"] == "failed" and failed["reason"]
