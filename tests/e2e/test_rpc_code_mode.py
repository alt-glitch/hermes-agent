"""Code mode through the real server (`hermes.rpc --stdio`, the scripted provider): a program's calls reach the
following client as one `program.changed` value under the `execute_code` call, each call with exactly one end; the
model's history holds only the program's result; a stop ends the program and the call it was running at once, and
nothing the program had not started runs."""

import json
import queue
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


Start = Callable[[list[dict[str, Any]]], tuple[Peer, Path, Path]]


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Start]:
    """A real `hermes.rpc --stdio` on a fresh home with code mode on: (client, provider log, working directory)."""
    providers, procs = [], []

    def start(steps: list[dict[str, Any]]) -> tuple[Peer, Path, Path]:
        home, log, work = tmp_path / "home", tmp_path / "requests.jsonl", tmp_path / "work"
        home.mkdir()
        work.mkdir()
        provider = fake_provider.serve(steps, log)
        providers.append(provider)
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{provider.server_address[1]}/v1\n"
            "code_execution:\n  code_mode: true\napprovals:\n  mode: off\n")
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
        if proc.stdin:
            proc.stdin.close()
        proc.wait(timeout=20)
    for provider in providers:
        provider.shutdown()
        provider.server_close()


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
    assert [(c["tool"], c["state"]["kind"]) for c in last["calls"]] == [("terminal", "interrupted")]
    assert not (work / "after.txt").exists()
    assert marker not in Path("/proc/self/cmdline").read_text()  # sanity: the marker names only the child
    alive = [p for p in Path("/proc").iterdir() if p.name.isdigit() and _cmdline(p).find(marker) >= 0]
    assert not alive, f"the program's command outlived the stop: {[_cmdline(p) for p in alive]}"


def _cmdline(proc: Path) -> str:
    try:
        return (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""
