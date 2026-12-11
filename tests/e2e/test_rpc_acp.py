"""An editor's view of `python -m hermes.rpc --acp`: the real process on stdio, a temp `HERMES_HOME`,
`tests/e2e/fake_provider.py` as the model. What an editor observes: the `initialize` answer, the
`session/update` notifications of a prompt (their kinds, ids and order, all before the prompt's
reply), the stop reason, a cancel, the transcript replayed by `session/load` in a new process,
`session/list`, `session/fork`, and the errors it gets for what it may not do."""

import importlib.util
import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_acp", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)

TOOL_TURN = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hello-from-tool"}}]},
             {"text": "The tool printed hello-from-tool."}]


class Editor:
    """One editor process connection: requests by id, every frame kept in arrival order."""

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        assert proc.stdin is not None and proc.stdout is not None
        self.proc, self._stdin = proc, proc.stdin
        self.frames: list[dict[str, Any]] = []
        self._inbox: queue.SimpleQueue[dict[str, Any] | None] = queue.SimpleQueue()
        self._ids = 0
        stdout = proc.stdout

        def read() -> None:
            for line in stdout:
                self._inbox.put(json.loads(line))
            self._inbox.put(None)

        threading.Thread(target=read, daemon=True).start()

    def send(self, method: str, params: dict[str, Any], *, notify: bool = False) -> int:
        frame: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self._ids += 1
            frame["id"] = self._ids
        self._stdin.write(json.dumps(frame).encode() + b"\n")
        self._stdin.flush()
        return self._ids

    def reply(self, ident: int, timeout: float = 30) -> dict[str, Any]:
        """Wait for the reply to request *ident*; frames before it stay in `frames`."""
        deadline = time.monotonic() + timeout
        while True:
            for frame in self.frames:
                if frame.get("id") == ident and "method" not in frame:
                    return frame
            remaining = deadline - time.monotonic()
            assert remaining > 0, f"no reply to {ident}; last frames {self.frames[-3:]}"
            try:
                frame = self._inbox.get(timeout=remaining)
            except queue.Empty:
                continue
            assert frame is not None, "the server closed its output"
            self.frames.append(frame)

    def answering(self, ident: int, answer: Callable[[dict[str, Any]], Any], timeout: float = 30) -> dict[str, Any]:
        """Wait for the reply to request *ident*, answering each request the server sends meanwhile."""
        deadline = time.monotonic() + timeout
        answered: set[int] = set()
        while True:
            for frame in self.frames:
                if "method" in frame and "id" in frame and frame["id"] not in answered:
                    answered.add(frame["id"])
                    reply = {"jsonrpc": "2.0", "id": frame["id"], "result": answer(frame)}
                    self._stdin.write(json.dumps(reply).encode() + b"\n")
                    self._stdin.flush()
                elif frame.get("id") == ident and "method" not in frame:
                    return frame
            remaining = deadline - time.monotonic()
            assert remaining > 0, f"no reply to {ident}; last frames {self.frames[-3:]}"
            try:
                frame = self._inbox.get(timeout=remaining)
            except queue.Empty:
                continue
            assert frame is not None, "the server closed its output"
            self.frames.append(frame)

    def call(self, method: str, params: dict[str, Any], timeout: float = 30) -> Any:
        reply = self.reply(self.send(method, params), timeout)
        assert "result" in reply, reply
        return reply["result"]

    def updates(self, session: str, since: int = 0) -> list[dict[str, Any]]:
        return [f["params"]["update"] for f in self.frames[since:]
                if f.get("method") == "session/update" and f["params"]["sessionId"] == session]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[Callable[[list[dict[str, Any]]], Path]]:
    servers = []

    def make(steps: list[dict[str, Any]]) -> Path:
        home = tmp_path / "home"
        home.mkdir(exist_ok=True)
        server = fake_provider.serve(steps, tmp_path / "requests.jsonl")
        servers.append(server)
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        return home

    yield make
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def editor(world: Any) -> Iterator[Callable[..., tuple[Editor, Path]]]:
    procs: list[subprocess.Popen[bytes]] = []
    homes: list[Path] = []

    def start(steps: list[dict[str, Any]] | None = None,
              capabilities: dict[str, Any] | None = None) -> tuple[Editor, Path]:
        if steps is not None or not homes:
            homes.append(world(steps or []))
        home = homes[-1]
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {
            "HERMES_HOME": str(home), "TZ": "UTC", "NO_COLOR": "1"}
        proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--acp"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=home)
        procs.append(proc)
        peer = Editor(proc)
        peer.call("initialize", {"protocolVersion": 1,
                                 "clientCapabilities": {"fs": {"readTextFile": True}} | (capabilities or {})})
        return peer, home

    yield start
    for proc in procs:
        if proc.stdin:
            proc.stdin.close()
        proc.wait(timeout=20)


def test_initialize_advertises_sessions_and_the_setup_auth_method(editor: Any) -> None:
    peer, _home = editor(TOOL_TURN)
    answer = peer.frames[0]["result"]
    assert answer["protocolVersion"] == 1
    assert answer["agentCapabilities"]["loadSession"] is True
    assert answer["agentCapabilities"]["sessionCapabilities"] == {"fork": {}, "list": {}, "resume": {}}
    assert answer["agentInfo"]["name"] == "hermes-agent"
    assert [m["id"] for m in answer["authMethods"]] == ["custom", "hermes-setup"]
    assert peer.call("authenticate", {"methodId": "hermes-setup"}) == {}
    assert peer.call("authenticate", {"methodId": "someone-else"}) == {}  # the SDK answers a refusal (None) as {}
    unknown = peer.reply(peer.send("session/close", {"sessionId": "x"}))
    assert unknown["error"]["code"] == -32601


def test_a_tool_turn_streams_its_updates_before_the_end_turn_reply(editor: Any) -> None:
    peer, home = editor(TOOL_TURN)
    opened = peer.call("session/new", {"cwd": str(home), "mcpServers": []})
    session = opened["sessionId"]
    assert opened["models"]["currentModelId"] == "custom:fake-model"
    assert opened["modes"]["currentModeId"] == "default"
    assert [o["id"] for o in opened["configOptions"]] == ["edit_approval_policy", "model", "reasoning_effort"]
    assert opened["_meta"]["hermes"]["sessionProvenance"]["acpSessionId"] == session

    mark = len(peer.frames)
    ident = peer.send("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "Run echo."}]})
    reply = peer.reply(ident)
    assert reply["result"]["stopReason"] == "end_turn"
    assert reply["result"]["usage"]["totalTokens"] > 0
    updates = peer.updates(session, mark)
    assert peer.frames.index(reply) == len(peer.frames) - 1  # every update came first
    titles = [u["title"] for u in updates if u["sessionUpdate"] == "session_info_update"]
    assert set(titles) <= {"Run echo.", "Fake title"}  # the title arrives when the turn ends, or after
    updates = [u for u in updates if u["sessionUpdate"] != "session_info_update"]
    kinds = [u["sessionUpdate"] for u in updates]
    assert kinds[:2] == ["tool_call", "tool_call_update"] and set(kinds[2:]) == {"agent_message_chunk"}
    start, done = updates[0], updates[1]
    assert start["title"] == "terminal: echo hello-from-tool" and start["kind"] == "execute"
    assert start["content"][0]["content"]["text"] == "$ echo hello-from-tool"
    assert done["toolCallId"] == start["toolCallId"] and done["status"] == "completed"
    assert "hello-from-tool" in done["content"][0]["content"]["text"]
    chunks = updates[2:]
    assert "".join(c["content"]["text"] for c in chunks) == "The tool printed hello-from-tool."
    assert len({c["messageId"] for c in chunks}) == 1
    uuid.UUID(chunks[0]["messageId"])


def test_cancel_during_a_slow_step_answers_cancelled(editor: Any) -> None:
    peer, home = editor([{"delay": 2.0, "text": "A long answer that never arrives."}])
    session = peer.call("session/new", {"cwd": str(home), "mcpServers": []})["sessionId"]
    mark = len(peer.frames)
    ident = peer.send("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "Take your time."}]})
    time.sleep(0.5)
    peer.send("session/cancel", {"sessionId": session}, notify=True)
    started = time.monotonic()
    assert peer.reply(ident)["result"]["stopReason"] == "cancelled"
    assert time.monotonic() - started < 10
    leaked = [u for u in peer.updates(session, mark) if "never arrives" in json.dumps(u)]
    assert not leaked, leaked


def test_a_new_process_lists_loads_and_forks_the_finished_session(editor: Any) -> None:
    first, home = editor(TOOL_TURN)
    session = first.call("session/new", {"cwd": str(home), "mcpServers": []})["sessionId"]
    first.call("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "Run echo."}]})

    second, _home = editor()
    listed = second.call("session/list", {})["sessions"]
    # The model's title replaces the derived one a moment after the answer.
    assert [(s["sessionId"], s["cwd"]) for s in listed] == [(session, str(home))]
    assert listed[0]["title"] in ("Run echo.", "Fake title")
    assert second.call("session/list", {"cwd": "/nowhere"})["sessions"] == []

    mark = len(second.frames)
    ident = second.send("session/load", {"sessionId": session, "cwd": str(home), "mcpServers": []})
    loaded = second.reply(ident)["result"]
    assert loaded["models"]["currentModelId"] == "custom:fake-model"
    replay = second.updates(session, mark)
    assert [u["sessionUpdate"] for u in replay] == ["user_message_chunk", "tool_call", "tool_call_update",
                                                     "agent_message_chunk"]
    assert replay[0]["content"]["text"] == "Run echo."
    assert replay[1]["title"] == "terminal: echo hello-from-tool"
    assert replay[2]["status"] == "completed" and replay[2]["toolCallId"] == replay[1]["toolCallId"]
    assert replay[3]["content"]["text"] == "The tool printed hello-from-tool."

    child = second.call("session/fork", {"sessionId": session, "cwd": str(home), "mcpServers": []})["sessionId"]
    assert child != session
    mark = len(second.frames)
    second.call("session/resume", {"sessionId": child, "cwd": str(home), "mcpServers": []})
    assert next(u["sessionUpdate"] for u in second.updates(child, mark)) == "user_message_chunk"


def test_a_session_the_editor_does_not_hold_is_refused(editor: Any) -> None:
    peer, _home = editor(TOOL_TURN)
    refused = peer.reply(peer.send("session/prompt", {"sessionId": "nope", "prompt": [{"type": "text", "text": "hi"}]}))
    assert refused["error"]["code"] == -32603 and refused["error"]["data"]["details"] == "not_found"
    missing = peer.reply(peer.send("session/load", {"sessionId": "nope", "cwd": "/", "mcpServers": []}))
    assert missing["error"]["data"]["details"] == "not_found"


def test_an_approval_is_a_permission_card_and_its_answer_runs_the_command(editor: Any) -> None:
    peer, home = editor([{"tool_calls": [{"name": "terminal", "arguments": {"command": "rm -rf ./nothing-here"}}]},
                         {"text": "Removed."}])
    session = peer.call("session/new", {"cwd": str(home), "mcpServers": []})["sessionId"]
    ident = peer.send("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "Clean up."}]})
    reply = peer.answering(ident, lambda f: {"outcome": {"outcome": "selected", "optionId": "allow_once"}})
    assert reply["result"]["stopReason"] == "end_turn"
    (asked,) = [f for f in peer.frames if f.get("method") == "session/request_permission"]
    card = asked["params"]["toolCall"]
    assert asked["params"]["sessionId"] == session and card["kind"] == "execute" and card["status"] == "pending"
    assert "rm -rf ./nothing-here" in card["title"]
    assert [o["optionId"] for o in asked["params"]["options"]][0] == "allow_once"
    closed = [u for u in peer.updates(session) if u.get("toolCallId") == card["toolCallId"]]
    assert closed == [{"sessionUpdate": "tool_call_update", "toolCallId": card["toolCallId"], "status": "completed"}]
    done = [u for u in peer.updates(session) if u["sessionUpdate"] == "tool_call_update" and u.get("kind") == "execute"]
    assert done and done[-1]["status"] == "completed"


CLARIFY_TURN = [{"tool_calls": [{"name": "clarify", "arguments": {
    "questions": [{"question": "Which colour?", "choices": ["red", "blue"]}]}}]}, {"text": "Noted."}]


@pytest.mark.parametrize("form", [False, True], ids=["card", "form"])
def test_a_clarifying_question_is_a_form_when_the_editor_renders_forms_else_a_card(editor: Any, form: bool) -> None:
    peer, home = editor(CLARIFY_TURN, {"elicitation": {"form": {}}} if form else None)
    session = peer.call("session/new", {"cwd": str(home), "mcpServers": []})["sessionId"]
    ident = peer.send("session/prompt", {"sessionId": session, "prompt": [{"type": "text", "text": "Ask me."}]})
    pick = ({"action": "accept", "content": {"answer": "blue"}} if form
            else {"outcome": {"outcome": "selected", "optionId": "choice-1"}})
    assert peer.answering(ident, lambda f: pick)["result"]["stopReason"] == "end_turn"
    (asked,) = [f for f in peer.frames if "method" in f and "id" in f]
    if form:
        assert asked["method"] == "elicitation/create" and asked["params"]["message"] == "Which colour?"
        assert asked["params"]["requestedSchema"]["properties"]["answer"]["enum"][1] == "blue"
    else:
        assert asked["method"] == "session/request_permission"
        assert [o["name"] for o in asked["params"]["options"]][1:] == ["blue", "Skip"]
    results = [u for u in peer.updates(session) if u["sessionUpdate"] == "tool_call_update" and u.get("kind") == "other"
               and u["status"] == "completed" and not u["toolCallId"].startswith("clarify-")]
    assert "blue" in results[-1]["content"][0]["content"]["text"]
