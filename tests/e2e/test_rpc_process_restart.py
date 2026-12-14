"""A background process outlives the server that started it (`plans/product.md` §5; terminal-v1 #36).

`python -m hermes.rpc --stdio` runs a turn whose `terminal` call starts `sleep 900` in the background; the server
is then killed (SIGKILL, as a crash or the terminal UI's restart) and a fresh server opens the same profile. What a
client sees through the fresh server: the process still running is listed as running, reattached, under the tool
call that started it, and a person can stop it; one that ended while no server ran is listed `lost`
(`owner_died`); one that ends by itself after it was reattached ends `lost` (`exit_unseen`), told once on the
stream. Never silently dropped. (`main` re-adopts a live process on start too: `recover_from_checkpoint`,
7550800d8b; it then drops one that ends without a word, where this build says how it ended.)
"""

import json
import os
import queue
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer, environ

from hermes.core.proc import ProcessId
from hermes.tools.exec.spawn import Tree

pytestmark = pytest.mark.platforms("linux")

SLEEPER = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 900", "background": True}}]},
           {"text": "It runs in the background."}]


class Server:
    def __init__(self, proc: subprocess.Popen[bytes], peer: Peer) -> None:
        self.proc, self.peer = proc, peer

    def crash(self) -> None:
        self.proc.send_signal(signal.SIGKILL)
        self.proc.wait(timeout=10)


@pytest.fixture
def servers(tmp_path: Path) -> Iterator[Callable[[], Server]]:
    home, log = tmp_path / "home", tmp_path / "requests.jsonl"
    home.mkdir()
    provider = fake_provider.serve(SLEEPER, log)
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{provider.server_address[1]}/v1\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    started: list[subprocess.Popen[bytes]] = []

    def start() -> Server:
        proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environ(home), cwd=home)
        started.append(proc)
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

        peer = Peer(send, recv)
        peer.call("hello", {"protocol": 1, "client": "e2e"})
        return Server(proc, peer)

    yield start
    trees = [_tree(row) for row in _rows(home)] + LEFT
    LEFT.clear()
    for proc in started:
        if proc.poll() is None:
            proc.send_signal(signal.SIGKILL)
            proc.wait(timeout=10)
    for tree in trees:  # a process the test left running (a failed assertion) is ended by its verified identity
        tree.kill(0.5)
    provider.shutdown()
    provider.server_close()


LEFT: list[Tree] = []
"""Trees a test saw, ended by their verified identity at teardown whatever the test's outcome."""


def _rows(home: Path) -> list[dict[str, Any]]:
    path = home / "processes.json"
    return json.loads(path.read_text()) if path.exists() else []


def _tree(row: dict[str, Any]) -> Tree:
    tree = Tree(ProcessId.parse(row["host_id"]), row["exec_tag"])
    LEFT.append(tree)
    return tree


def _start_sleeper(server: Server) -> tuple[str, str]:
    """A turn that starts `sleep 900` in the background; (its process id, the tool call's id)."""
    peer = server.peer
    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "Start a sleeper.",
                            "create": {"source": "tui"}})
    peer.until("turn.finished")
    call = next(e["event"]["call"] for e in peer.events if e["event"]["kind"] == "tool.started")
    started = next(e["event"]["process"] for e in peer.events if e["event"]["kind"] == "process.changed")
    assert started["started_by"]["call"] == call
    return started["id"], call


def _changes(peer: Peer, process: str) -> list[dict[str, Any]]:
    return [e["event"]["process"] for e in peer.events
            if e["event"]["kind"] == "process.changed" and e["event"]["process"]["id"] == process]


def test_a_running_process_is_reattached_by_the_next_server_and_a_person_can_stop_it(
        servers: Callable[[], Server], tmp_path: Path) -> None:
    first = servers()
    process, call = _start_sleeper(first)
    first.crash()
    tree = _tree(next(row for row in _rows(tmp_path / "home") if row["session_id"] == process))
    assert tree.members(), "the sleeper outlives the server that started it"

    second = servers()
    listed = second.peer.call("processes.list", {"session": "chat-1"})["processes"]
    assert [p["id"] for p in listed] == [process]
    [value] = listed
    assert value["state"]["kind"] == "running" and value["reattached_at"] is not None
    assert value["started_by"] == {"session": "chat-1", "turn": 1, "call": call, "via": "terminal"}
    assert value["command"] == "sleep 900" and value["output"]["seen"] == 0
    assert [row["owner_pid"] for row in _rows(tmp_path / "home")] == [second.proc.pid]

    second.peer.call("session.follow", {"session": "chat-1"})
    stopped = second.peer.call("processes.stop", {"session": "chat-1", "process": process})
    assert stopped["state"]["kind"] == "signalled" and stopped["state"]["stopped_by"] == "user"
    assert not tree.members(), "a stop ends the reattached tree"
    second.peer.pump(lambda: any(p["state"]["kind"] != "running" for p in _changes(second.peer, process)))
    assert [p["state"]["kind"] for p in _changes(second.peer, process)] == ["signalled"]
    assert second.peer.call("processes.list", {"session": "chat-1"})["processes"][0]["state"] == stopped["state"]
    assert _rows(tmp_path / "home") == []

    third = servers()  # the receipt keeps the end and the reattachment once the second server is gone too
    [kept] = third.peer.call("processes.list", {"session": "chat-1"})["processes"]
    assert kept["state"] == stopped["state"] and kept["reattached_at"] == value["reattached_at"]
    assert kept["started_by"]["call"] == call


def test_a_process_that_ended_while_no_server_ran_is_listed_lost_not_dropped(
        servers: Callable[[], Server], tmp_path: Path) -> None:
    first = servers()
    process, _call = _start_sleeper(first)
    first.crash()
    [row] = _rows(tmp_path / "home")
    assert _tree(row).kill(0.5)

    second = servers()
    [value] = second.peer.call("processes.list", {"session": "chat-1"})["processes"]
    assert value["id"] == process and value["state"]["kind"] == "lost" and value["state"]["cause"] == "owner_died"
    assert _rows(tmp_path / "home") == []


def test_a_reattached_process_that_ends_by_itself_ends_lost_exit_unseen_once(
        servers: Callable[[], Server], tmp_path: Path) -> None:
    first = servers()
    process, _call = _start_sleeper(first)
    first.crash()
    [row] = _rows(tmp_path / "home")
    tree = _tree(row)

    second = servers()
    second.peer.call("session.follow", {"session": "chat-1"})
    [value] = second.peer.call("processes.list", {"session": "chat-1"})["processes"]
    assert value["state"]["kind"] == "running"
    assert tree.kill(0.5), "ended from outside Hermes: no server collects its status"
    second.peer.pump(lambda: bool(_changes(second.peer, process)))
    assert [p["state"] for p in _changes(second.peer, process)] == [
        {"kind": "lost", "cause": "exit_unseen", "at": _changes(second.peer, process)[0]["state"]["at"]}]
    [listed] = second.peer.call("processes.list", {"session": "chat-1"})["processes"]
    assert listed["state"]["cause"] == "exit_unseen"
    assert os.path.exists(listed["output"]["receipt"]) and _rows(tmp_path / "home") == []
