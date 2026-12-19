"""`computer_use` with `device="user"` through the real server: `python -m hermes.rpc --ws`, a scripted Desktop
declaring a computer that has cua-driver, `tests/e2e/fake_provider.py` as the model.

The Desktop answers `device.authorize` with a once-grant and runs each `device.exec` with real bash on the "user's
computer": the real cua-driver on its own Xvfb display (cua_device_shell.Computer, which also ends whatever the
scripts left running there). One computer_use call asks consent once ("Use your screen: capture"), starts the
driver there and brings the screenshot of the user's window back to the conversation; this host has no screen.
"""

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.differential import test_tools_computer_use_device_vs_main as device_vs_main
from tests.differential.cua_device_shell import Computer
from tests.e2e import test_rpc_conversation as conversation
from tests.e2e.test_rpc_user_device import DEVICE_METHODS, _device
from websockets.sync.client import connect
from websockets.typing import Subprotocol

world = conversation.world
display = device_vs_main.display   # the user's computer's display
DRIVER = device_vs_main.DRIVER
pytestmark = [pytest.mark.platforms("linux"),
              pytest.mark.skipif(not DRIVER.is_file(), reason="needs the baseline runtime's cua-driver")]


class Desktop(conversation.Peer):
    def __init__(self, send: Any, recv: Any, computer: Computer) -> None:
        super().__init__(send, recv)
        self.computer = computer
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def pump(self, done: Any, timeout: float = 30) -> None:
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
            code, output = self.computer.run(args["command"], args["timeout_s"], args.get("stdin"))
            result = {"output": output, "exit_code": code}
        self._send(json.dumps({"jsonrpc": "2.0", "id": key, "result": result}))


@pytest.fixture
def computer(tmp_path: Path, display: str) -> Iterator[Computer]:
    root = tmp_path / "laptop"
    (root / ".tmp").mkdir(parents=True)
    env = {"PATH": f"{DRIVER.parent}:/usr/bin:/bin", "HOME": str(root), "DISPLAY": display, "LANG": "C.UTF-8",
           "CUA_DRIVER_RS_TELEMETRY_ENABLED": "0"}
    machine = Computer(str(root / ".tmp"), env)
    window = subprocess.Popen(["xmessage", "-geometry", "300x120+40+40", "Hello from the laptop"], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        yield machine
    finally:
        window.kill()
        window.wait(5)
        machine.end()


def test_a_capture_on_the_users_screen_asks_once_and_shows_the_model_that_screen(
        world: Any, tmp_path: Path, computer: Computer) -> None:
    capture = {"tool_calls": [{"name": "computer_use", "arguments": {"action": "capture", "device": "user"}}]}
    describe = {"tool_calls": [{"name": "tool_describe", "arguments": {"names": ["computer_use"]}}]}
    home, log = world([describe, capture, {"text": "I can see your screen."}])
    root = Path(computer.cwd).parent
    env = conversation.environ(home) | {"HERMES_CUA_DRIVER_CMD": str(DRIVER)}   # this host has a driver too
    env.pop("DISPLAY", None)                                                       # but no screen
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--ws", "127.0.0.1:0"], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=env, cwd=home)
    try:
        assert proc.stdout is not None
        ready = json.loads(proc.stdout.readline())
        protocols = [Subprotocol("hermes.wire.v1"), Subprotocol(f"hermes.token.{ready['token']}")]
        socket = connect(ready["url"], subprotocols=protocols, open_timeout=5)
        desktop = Desktop(socket.send, lambda timeout: str(socket.recv(timeout=timeout)), computer)
        desktop.call("hello", {"protocol": 1, "client": "desktop", "desktop": DEVICE_METHODS})
        device = _device(root) | {"temp_dir": computer.cwd, "computer_use": True}
        assert desktop.call("device.declare", {"device": device}) == {"ok": True}
        desktop.call("session.follow", {"session": "cu-1"})
        desktop.call("turn.send", {"session": "cu-1", "request": "cu-1-a", "text": "look at my screen",
                                   "create": {"source": "desktop", "cwd": str(tmp_path)}})
        assert desktop.until("turn.finished", timeout=120)["event"]["outcome"] == "answered"
        methods = [method for method, _ in desktop.asked]
        assert methods.count("device.authorize") == 1 and methods[0] == "device.authorize"
        assert methods[-1] == "device.release" and "device.exec" in methods
        authorize = desktop.asked[0][1]
        assert (authorize["tool"], authorize["summary"]) == ("computer_use", "Use your screen: capture")
        execs = [args["command"] for method, args in desktop.asked if method == "device.exec"]
        assert any(" serve --no-permissions-gate --permission-mode standard " in c for c in execs)
        requests = [json.loads(line)["body"] for line in log.read_text().splitlines()]
        described = json.loads(next(m["content"] for m in requests[1]["messages"] if m["role"] == "tool"))
        schema = described["tools"]["computer_use"]   # deferred: the model reads its schema through tool_describe
        assert schema["parameters"]["properties"]["device"]["enum"] == ["agent", "user"]
        captured = json.loads(requests[2]["messages"][-1]["content"])
        assert (captured["app"], captured["width"], captured["height"]) == ("Xmessage", 300, 120)   # the user's window
        assert "_warning" not in captured
        png = Path(captured["screenshot_path"]).read_bytes()   # fetched back from the user's computer
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert (int.from_bytes(png[16:20]), int.from_bytes(png[20:24])) == (300, 120)
        socket.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)
