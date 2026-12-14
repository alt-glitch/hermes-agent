"""Code mode through the real server (`hermes.rpc --stdio`, the scripted provider): a program's calls reach the
following client as one `program.changed` value under the `execute_code` call, each call with exactly one end; the
model's history holds only the program's result; a stop ends the program and the call it was running at once, and
nothing the program had not started runs."""

import json
import os
import queue
import select
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer, environ

PROGRAM = """\
from concurrent.futures import ThreadPoolExecutor
from hermes_tools import read_file, ToolError
with ThreadPoolExecutor() as pool:
    pages = list(pool.map(read_file, ["a.txt", "b.txt", "c.txt"]))
print("lines:", [p["total_lines"] for p in pages])
try:
    read_file("missing.txt")
except ToolError as e:
    print("caught", e.status)
"""


Start = Callable[..., tuple[Peer, Path, Path]]   # (steps, config after `code_mode`) -> (client, provider log, work)
# `reopen=True` stops the servers started so far and serves the same home again (a session opened later).


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Start]:
    """A real `hermes.rpc --stdio` on a fresh home with code mode on: (client, provider log, working directory)."""
    providers, procs = [], []

    def start(steps: list[dict[str, Any]], config: str = "approvals:\n  mode: off\n", *,
              reopen: bool = False) -> tuple[Peer, Path, Path]:
        home, log, work = tmp_path / "home", tmp_path / f"requests-{len(procs)}.jsonl", tmp_path / "work"
        if reopen:
            for running in procs:
                _stop(running)
        home.mkdir(exist_ok=reopen)
        work.mkdir(exist_ok=reopen)
        provider = fake_provider.serve(steps, log)
        providers.append(provider)
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{provider.server_address[1]}/v1\n"
            "code_execution:\n  code_mode: true\n" + config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environ(home), cwd=home)
        procs.append(proc)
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

        client = Peer(send, recv)
        client.call("hello", {"protocol": 1, "client": "e2e"})
        return client, log, work

    yield start
    for proc in procs:
        _stop(proc)
    for provider in providers:
        provider.shutdown()
        provider.server_close()


def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.stdin and not proc.stdin.closed:
        proc.stdin.close()
    proc.wait(timeout=20)


def _programs(peer: Any) -> list[dict[str, Any]]:
    return [e["event"]["program"] for e in peer.events if e["event"]["kind"] == "program.changed"]


def _ends(programs: list[dict[str, Any]]) -> dict[int, list[str]]:
    """Each call's states in the order the stream showed them, repeats collapsed."""
    seen: dict[int, list[str]] = {}
    for program in programs:
        for call in program["calls"]:
            states = seen.setdefault(call["index"], [])
            if not states or states[-1] != call["state"]["kind"]:
                states.append(call["state"]["kind"])
    return seen


def test_a_programs_calls_stream_as_one_value_and_only_its_result_reaches_the_model(server: Start) -> None:
    peer, log, work = server([{"tool_calls": [{"name": "execute_code", "arguments": {"code": PROGRAM}}]},
                              {"text": "Three files: 1, 2 and 3 lines."}])
    for name, lines in (("a.txt", 1), ("b.txt", 2), ("c.txt", 3)):
        (work / name).write_text("x\n" * lines)
    peer.call("session.follow", {"session": "code-1"})
    peer.call("turn.send", {"session": "code-1", "request": "r1", "text": "Count lines.",
                            "create": {"source": "tui", "cwd": str(work)}})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"

    started = next(e["event"] for e in peer.events if e["event"]["kind"] == "tool.started")
    programs = _programs(peer)
    assert programs and all(p["call"] == started["call"] and p["session"] == "code-1" for p in programs)
    last = programs[-1]
    assert last["state"]["kind"] == "succeeded"
    assert [c["tool"] for c in last["calls"]] == ["read_file"] * 4
    assert sorted(json.loads(c["arguments"])["path"] for c in last["calls"]) == ["a.txt", "b.txt", "c.txt",
                                                                                "missing.txt"]
    for index, states in _ends(programs).items():
        assert states[0] == "running" and len(states) == 2, (index, states)  # one start, exactly one end
    by_path = {json.loads(c["arguments"])["path"]: c["state"] for c in last["calls"]}
    assert by_path["missing.txt"]["kind"] == "failed" and by_path["missing.txt"]["status"] == "error"
    assert all(by_path[p]["kind"] == "succeeded" for p in ("a.txt", "b.txt", "c.txt"))
    assert [p["state"]["kind"] for p in programs].count("succeeded") == 1

    turns = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    turns = [b for b in turns if b.get("tools")]
    tools = [m for m in turns[-1]["messages"] if m["role"] == "tool"]
    assert len(tools) == 1 and "lines: [1, 2, 3]" in tools[0]["content"] and "caught error" in tools[0]["content"]
    described = next(t for t in turns[0]["tools"] if t["function"]["name"] == "execute_code")["function"]
    assert "read_file(path: str" in described["description"] and "ToolError" in described["description"]
    assert all(t["tools"] == turns[0]["tools"] for t in turns), "tools[] changed within the conversation"


def test_a_stop_ends_the_program_and_its_running_call_and_nothing_queued_runs(server: Start) -> None:
    marker = f"hermes-code-mode-{uuid.uuid4().hex[:8]}"
    program = (f"from hermes_tools import terminal, write_file\n"
               f"terminal('sleep 30; echo {marker}')\nwrite_file('after.txt', 'never')\n")
    peer, _log, work = server([{"tool_calls": [{"name": "execute_code", "arguments": {"code": program}}]},
                               {"text": "unused"}])
    peer.call("session.follow", {"session": "code-2"})
    peer.call("turn.send", {"session": "code-2", "request": "r1", "text": "Run it.",
                            "create": {"source": "tui", "cwd": str(work)}})
    peer.pump(lambda: any(c["tool"] == "terminal" and c["state"]["kind"] == "running"
                          for p in _programs(peer) for c in p["calls"]), timeout=60)
    peer.call("turn.interrupt", {"session": "code-2"})
    assert peer.until("turn.finished", timeout=15)["event"]["outcome"] == "interrupted"

    peer.pump(lambda: _programs(peer)[-1]["state"]["kind"] != "running", timeout=15)
    last = _programs(peer)[-1]
    assert last["state"]["kind"] == "interrupted"
    first, *later = last["calls"]
    assert (first["tool"], first["state"]["kind"]) == ("terminal", "interrupted")
    # the program may issue its next call before its kernel is killed: that call is refused, never run
    assert [(c["tool"], c["state"]) for c in later] in ([], [("write_file", {"kind": "refused", "reason": "stopped"})])
    assert not (work / "after.txt").exists()
    assert marker not in Path("/proc/self/cmdline").read_text()  # sanity: the marker names only the child
    alive = [p for p in Path("/proc").iterdir() if p.name.isdigit() and _cmdline(p).find(marker) >= 0]
    assert not alive, f"the program's command outlived the stop: {[_cmdline(p) for p in alive]}"


def test_a_nested_command_is_put_to_the_client_and_waiting_for_it_is_not_program_time(server: Start) -> None:
    """The program's terminal call asks for approval: the client gets the prompt under the execute_code call and
    answers it after the program's own work has run past its 1 s timeout; the program then finishes, the command
    having run once."""
    program = ("import os, threading, time\nopen('pid', 'w').write(str(os.getpid()))\n"
               "def work():\n    time.sleep(2)\n    open('ready', 'w').write('x')\n"   # the program's own 2 s of work
               "threading.Thread(target=work).start()\n"
               "from hermes_tools import terminal\nterminal('rm -rf build')\nprint('built')\n")
    peer, log, work = server([{"tool_calls": [{"name": "execute_code", "arguments": {"code": program}}]},
                              {"text": "Done."}], "  timeout: 1\napprovals:\n  mode: manual\n")
    (work / "build").mkdir()
    os.mkfifo(work / "ready")
    ready = os.open(work / "ready", os.O_RDONLY | os.O_NONBLOCK)
    try:
        peer.call("session.follow", {"session": "code-3"})
        peer.call("turn.send", {"session": "code-3", "request": "r1", "text": "Clean the build.",
                                "create": {"source": "tui", "cwd": str(work)}})
        prompt = peer.until("prompt.opened", timeout=60)["event"]["prompt"]
        ended = os.pidfd_open(int((work / "pid").read_text()))
        try:   # the program's work is done (or, wrongly, its kernel was killed at the deadline)
            select.select([ready, ended], [], [], 60)
        finally:
            os.close(ended)
    finally:
        os.close(ready)
    execute_code = next(e["event"] for e in peer.events if e["event"]["kind"] == "tool.started")
    assert prompt["kind"] == "approval" and prompt["call"] == execute_code["call"]
    assert "rm -rf build" in prompt["detail"]
    answer = {"kind": "approval", "decision": "once"}
    assert peer.call("turn.respond", {"session": "code-3", "prompt": prompt["id"], "answer": answer})["accepted"]
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"

    last = _programs(peer)[-1]
    assert last["state"]["kind"] == "succeeded"
    assert [(c["tool"], c["state"]["kind"]) for c in last["calls"]] == [("terminal", "succeeded")]
    assert not (work / "build").exists()
    turns = [b for b in (json.loads(line)["body"] for line in log.read_text().splitlines()) if b.get("tools")]
    tools = [m for m in turns[-1]["messages"] if m["role"] == "tool"]
    assert '"status": "success"' in tools[0]["content"] and "built" in tools[0]["content"], tools


def _cmdline(proc: Path) -> str:
    try:
        return (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""


def test_a_session_opened_later_shows_the_programs_calls_and_the_model_is_sent_the_same_rows(server: Start) -> None:
    """D10: the program's calls are stored with the execute_code row. A new server on the same home lists them under
    the call in the session's history, as the live stream last showed them; the next turn sends the model the tool
    row it was sent before, byte for byte (the calls never reach the model)."""
    peer, log, work = server([{"tool_calls": [{"name": "execute_code", "arguments": {"code": PROGRAM}}]},
                              {"text": "Three files."}])
    for name, lines in (("a.txt", 1), ("b.txt", 2), ("c.txt", 3)):
        (work / name).write_text("x\n" * lines)
    peer.call("session.follow", {"session": "code-4"})
    peer.call("turn.send", {"session": "code-4", "request": "r1", "text": "Count lines.",
                            "create": {"source": "tui", "cwd": str(work)}})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    live = _programs(peer)[-1]
    committed = [e["event"]["message"] for e in peer.events
                 if e["event"]["kind"] == "message.committed" and e["event"]["message"]["role"] == "tool"]
    assert [[p["kind"] for p in m["parts"]] for m in committed] == [["tool_result", "program"]]
    assert committed[0]["parts"][1]["program"] == live, "the committed row carries the program as stored"
    first_sent = [b for b in (json.loads(line)["body"] for line in log.read_text().splitlines()) if b.get("tools")]
    tool_row = next(m for m in first_sent[-1]["messages"] if m["role"] == "tool")

    peer, log, _work = server([{"text": "You are welcome."}], reopen=True)
    rows = peer.call("sessions.messages", {"session": "code-4", "limit": 100})["messages"]
    parts = [p for m in rows if m["role"] == "tool" for p in m["parts"]]
    assert [p["kind"] for p in parts] == ["tool_result", "program"] and parts[0]["call"] == live["call"]
    assert parts[1]["program"] == live, "history shows the program as the stream last showed it"
    assert [c["state"]["kind"] for c in parts[1]["program"]["calls"]].count("succeeded") == 3

    peer.call("session.follow", {"session": "code-4"})
    peer.call("turn.send", {"session": "code-4", "request": "r2", "text": "Thanks."})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    resumed = [b for b in (json.loads(line)["body"] for line in log.read_text().splitlines()) if b.get("tools")]
    assert [m for m in resumed[-1]["messages"] if m["role"] == "tool"] == [tool_row]
