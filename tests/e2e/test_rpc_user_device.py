"""`device="user"` through the real server: `python -m hermes.rpc --ws`, a scripted Desktop over the authenticated
WebSocket declaring the computer it runs on, `tests/e2e/fake_provider.py` as the model.

The Desktop answers `device.authorize` with a grant and runs each `device.exec` with real bash in a folder standing
for the user's computer; the server's conversation folder is elsewhere. A write the model sends with
`device="user"` lands on the user's computer and not on the server; after the Desktop turns the setting Off the same
call is refused in `main`'s words and nothing is asked or written (harness invariant 50).
"""

import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation
from websockets.sync.client import connect
from websockets.typing import Subprotocol

from hermes.tools.device.dispatch import WITHDRAWN_ERROR

world = conversation.world  # the conversation tests' fixture, shared
DEVICE_METHODS = ["device.authorize", "device.exec", "device.cancel", "device.release"]


class Desktop(conversation.Peer):
    """A Desktop window: answers the server's `device.*` requests while it waits for replies and events."""

    def __init__(self, send: Callable[[str], None], recv: Callable[[float], str], computer: Path) -> None:
        super().__init__(send, recv)
        self.computer = computer
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def pump(self, done: Callable[[], bool], timeout: float = 30) -> None:
        def answered() -> bool:
            for key in [key for key in self.replies if isinstance(key, str) and key.startswith("desktop:")]:
                self._answer(key, self.replies.pop(key))
            return done()
        super().pump(answered, timeout)

    def _answer(self, key: str, request: dict[str, Any]) -> None:
        method, args = request["method"], request["params"]["args"]
        self.asked.append((method, args))
        result: dict[str, Any] = {}
        if method == "device.authorize":
            result = {"grant": f"grant-{len(self.asked)}", "scope": "once"}
        elif method == "device.exec":
            env = {"HOME": str(self.computer), "PATH": os.environ["PATH"], "LANG": "C.UTF-8"}
            done = subprocess.run(["bash", "-c", args["command"]], cwd=self.computer, env=env, capture_output=True,
                                  input=args.get("stdin", ""), text=True, timeout=args["timeout_s"])
            result = {"output": done.stdout + done.stderr, "exit_code": done.returncode}
        self._send(json.dumps({"jsonrpc": "2.0", "id": key, "result": result}))


def _desktop(dial_url: str, token: str, computer: Path) -> Desktop:
    protocols = [Subprotocol("hermes.wire.v1"), Subprotocol(f"hermes.token.{token}")]
    socket = connect(dial_url, subprotocols=protocols, open_timeout=5)
    desktop = Desktop(socket.send, lambda timeout: str(socket.recv(timeout=timeout)), computer)
    desktop.call("hello", {"protocol": 1, "client": "desktop", "desktop": DEVICE_METHODS})
    return desktop


def _device(computer: Path) -> dict[str, Any]:
    return {"device_id": "laptop-0001", "mode": "ask", "os": "linux", "os_version": "Linux 6.1 (test)",
            "arch": "x86_64", "hostname": "laptop", "username": "ana", "home": str(computer), "shell": "bash",
            "shell_available": True, "cwd": str(computer), "temp_dir": str(computer / ".tmp")}


def _write(path: str) -> dict[str, Any]:
    return {"tool_calls": [{"name": "write_file",
                            "arguments": {"path": path, "content": "written by the agent\n", "device": "user"}}]}


def test_a_device_write_lands_on_the_users_computer_and_off_refuses_it(world: Any, tmp_path: Path) -> None:
    steps = [_write("notes.txt"), {"text": "Saved on your computer."}, _write("again.txt"), {"text": "It is off."}]
    home, log = world(steps)
    computer, server_dir = tmp_path / "laptop", tmp_path / "server-work"
    (computer / ".tmp").mkdir(parents=True)
    server_dir.mkdir()
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--ws", "127.0.0.1:0"], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=conversation.environ(home), cwd=home)
    try:
        assert proc.stdout is not None
        ready = json.loads(proc.stdout.readline())
        desktop = _desktop(ready["url"], ready["token"], computer)
        assert desktop.call("device.declare", {"device": _device(computer)}) == {"ok": True}
        desktop.call("session.follow", {"session": "dev-1"})
        desktop.call("turn.send", {"session": "dev-1", "request": "dev-1-a", "text": "save a note on my laptop",
                                   "create": {"source": "desktop", "cwd": str(server_dir)}})
        assert desktop.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
        assert (computer / "notes.txt").read_text() == "written by the agent\n"
        assert not (server_dir / "notes.txt").exists()
        methods = [method for method, _ in desktop.asked]
        assert methods[0] == "device.authorize" and "device.exec" in methods and methods[-1] == "device.release"
        authorize = desktop.asked[0][1]
        assert {k: authorize[k] for k in ("device_id", "tool", "summary", "detail", "profile")} == {
            "device_id": "laptop-0001", "tool": "write_file", "summary": "Write notes.txt",
            "detail": "written by the agent\n", "profile": "default"}
        first = json.loads(log.read_text().splitlines()[0])["body"]
        schema = next(t["function"] for t in first["tools"] if t["function"]["name"] == "write_file")
        assert schema["parameters"]["properties"]["device"]["enum"] == ["agent", "user"]
        system = first["messages"][0]["content"]
        system = system if isinstance(system, str) else "".join(part["text"] for part in system)
        assert "## User's computer" in system and "- Starting directory: " + str(computer) in system

        asked = len(desktop.asked)
        assert desktop.call("device.declare", {"device": {"device_id": "laptop-0001", "mode": "off"}}) == {"ok": True}
        desktop.call("turn.send", {"session": "dev-1", "request": "dev-1-b", "text": "and another"})
        assert desktop.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
        assert len(desktop.asked) == asked and not (computer / "again.txt").exists()
        assert not (server_dir / "again.txt").exists()
        rows = desktop.call("sessions.messages", {"session": "dev-1"})["messages"]
        results = [json.loads(m["parts"][0]["content"]) for m in rows if m["role"] == "tool"]
        assert results[-1] == {"success": False, "error": WITHDRAWN_ERROR}
    finally:
        proc.terminate()
        proc.wait(timeout=10)
