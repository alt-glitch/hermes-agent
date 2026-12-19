"""cua-driver on the user's computer (`computer_use` with `device="user"`) beside `main`'s transport
(tools/computer_use/cua_backend_device.py `_DeviceCuaSession`): the same calls through the same scripted computer
(bash there, cua_device_shell.py) send the same scripts, stdin and timeouts, in the same order, and give the same
structured results and screenshots.

Linux runs the real cua-driver on an Xvfb display (a short temp dir, and one past the socket-path cap: the socket
goes to /tmp). Windows (a named pipe; the screenshot read back from the file Hermes named, not the driver's
extended path) runs a stand-in driver that also writes a 1 MiB screenshot (two chunks under the app's output cap),
answers one call with no JSON (an error, the daemon kept) and one with "daemon is not running" (an error; the next
call starts it again).
"""

import base64
import hashlib
import json
import os
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main
from tests.differential.cua_device_shell import Computer
from tests.integration.waiting import until

from hermes.tools.desktop.computer_use.device_driver import DeviceDriver, Ran

HERE = Path(__file__).resolve().parent
RUNTIME = Path("/home/dev/workspaces/_refs/baseline-runtime")
DRIVER = RUNTIME / "cua-driver-0.52.0-linux-x64" / "cua-driver"
pytestmark = [pytest.mark.platforms("linux"), requires_main]

# Fields the driver fills afresh on every capture.
_VOLATILE = frozenset({"capture_id", "screenshot_file_path"})

STAND_IN = r'''#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
if args[0] in ("status", "stop"):
    sys.exit(0)
if args[0] == "mcp":
    tools = [{"name": "get_desktop_state", "inputSchema": {"properties": {"screenshot_out_file": {}}}},
             {"name": "list_windows", "inputSchema": {"properties": {}}}]
    for line in sys.stdin:
        message = json.loads(line)
        if message.get("id") == 1:
            print(json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}))
        if message.get("id") == 2:
            print(json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"tools": tools}}))
    sys.exit(0)
tool, body = args[1], json.loads(args[2])
if tool == "get_desktop_state":
    with open(body["screenshot_out_file"], "wb") as shot:
        shot.write(bytes(range(256)) * 4096)
    extended = "C:\\Users\\ana\\Temp\\" + body["screenshot_out_file"]
    print(json.dumps({"screen_width": 800, "screenshot_file_path": extended}))
elif tool == "garbled":
    print("cua-driver: something went wrong")
elif tool == "dies":
    print("Cua Driver daemon is not running")
    sys.exit(1)
else:
    print(json.dumps({"windows": []}))
'''

CALLS = [["list_windows", {}], ["get_desktop_state", {}]]
STAND_IN_CALLS = [*CALLS, ["garbled", {}], ["list_windows", {}], ["dies", {}], ["list_windows", {}]]


def _accepting(number: int) -> bool:
    """Whether an X server answers on display *number* (its abstract socket: the /tmp/.X11-unix file may not be
    visible from here)."""
    with socket.socket(socket.AF_UNIX) as probe:
        try:
            probe.connect(f"\0/tmp/.X11-unix/X{number}")
        except OSError:
            return False
    return True


@pytest.fixture
def display() -> Iterator[str]:
    number = 200 + os.getpid() % 500
    server = subprocess.Popen(["Xvfb", f":{number}", "-screen", "0", "800x600x24", "-nolisten", "tcp"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        until(lambda: _accepting(number) or server.poll() is not None, timeout=10, why="Xvfb started")
        assert server.poll() is None, f"Xvfb could not take display :{number}"
        yield f":{number}"
    finally:
        server.terminate()
        server.wait(5)


def _steady(structured: object) -> object:
    return {k: v for k, v in structured.items() if k not in _VOLATILE} if isinstance(structured, dict) else structured


def _main(case: dict[str, Any]) -> dict[str, Any]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    done = subprocess.run([str(launcher()), "python", str(HERE / "main_cua_device.py")], input=json.dumps(case),
                          env=env, capture_output=True, text=True, timeout=600, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    out = json.loads(done.stdout)
    # An error's words differ by design (main names its machine-wide daemon); that it is an error does not.
    out["results"] = [["error"] if r[0] == "error" else [_steady(r[0]), r[1], r[2]] for r in out["results"]]
    return out


def _ours(case: dict[str, Any]) -> dict[str, Any]:
    computer = Computer(case["cwd"], case["env"])

    class Local:
        def run(self, script: str, *, timeout: float, stdin: str | None = None) -> Ran:
            return Ran(*computer.run(script, timeout, stdin))

        def can_run_unasked(self) -> bool:
            return True

    shell = Local()
    driver = DeviceDriver(lambda: shell, case["temp_dir"], windows=case["windows"])
    results: list[list[Any]] = []
    try:
        for tool, args in case["calls"]:
            try:
                result = driver.call(tool, args, timeout=30.0)
            except RuntimeError:
                results.append(["error"])
                continue
            image = next((c["data"] for c in result["content"] if c["type"] == "image"), None)
            results.append([_steady(result["structuredContent"]), result["isError"],
                            hashlib.sha256(base64.b64decode(image)).hexdigest() if image else None])
        driver.close()
    finally:
        computer.end()
    return {"scripts": computer.scripts, "results": results}


def _case(tmp_path: Path, side: str, temp_dir: Path, bin_dir: Path, display: str, windows: bool,
          calls: list[list[Any]]) -> dict[str, Any]:
    home = tmp_path / side
    temp_dir.mkdir(parents=True, exist_ok=True)
    home.mkdir(exist_ok=True)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(home), "DISPLAY": display, "LANG": "C.UTF-8",
           "CUA_DRIVER_RS_TELEMETRY_ENABLED": "0"}
    return {"cwd": str(temp_dir), "env": env, "temp_dir": str(temp_dir), "windows": windows, "calls": calls}


def _both(tmp_path: Path, temp_dir: Path, bin_dir: Path, display: str, windows: bool,
          calls: list[list[Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    theirs = _main(_case(tmp_path, "main", temp_dir, bin_dir, display, windows, calls))
    ours = _ours(_case(tmp_path, "ours", temp_dir, bin_dir, display, windows, calls))
    return ours, theirs


@pytest.mark.skipif(not DRIVER.is_file(), reason="needs the baseline runtime's cua-driver")
@pytest.mark.parametrize("deep", [False, True])
def test_the_real_driver_on_a_linux_computer_is_driven_as_main_drives_it(tmp_path: Path, display: str,
                                                                        deep: bool) -> None:
    # A short temp dir has to be short wherever pytest puts tmp_path: a private one under /tmp, removed after.
    short = Path(tempfile.mkdtemp(prefix="hc-", dir="/tmp"))
    temp_dir = tmp_path / ("t" + "/deeper" * 12) if deep else short
    try:
        ours, theirs = _both(tmp_path, temp_dir, DRIVER.parent, display, False, CALLS)
    finally:
        shutil.rmtree(short, ignore_errors=True)
    assert ours == theirs, json.dumps({"ours": ours, "main": theirs}, indent=1)[:6000]
    starts = [s for s, _, _ in theirs["scripts"] if "serve" in s]
    assert len(starts) == 1 and ("--socket /tmp/hcua-X.sock" in starts[0]) is deep
    assert theirs["results"][1][2] is not None   # the screenshot came back


def test_a_windows_computer_with_a_stand_in_driver_is_driven_as_main_drives_it(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "cua-driver").write_text(STAND_IN)
    (bin_dir / "cua-driver").chmod(0o755)
    ours, theirs = _both(tmp_path, tmp_path / "Temp", bin_dir, "", True, STAND_IN_CALLS)
    assert ours == theirs, json.dumps({"ours": ours, "main": theirs}, indent=1)[:6000]
    shot = hashlib.sha256(bytes(range(256)) * 4096).hexdigest()
    assert [r[-1] if r[0] != "error" else "error" for r in theirs["results"]] == [
        None, shot, "error", None, "error", None]
    assert sum("--socket //./pipe/hcua-X" in s and "mcp" in s for s, _, _ in theirs["scripts"]) == 2  # restarted
    assert sum("__FETCH_X__" in s for s, _, _ in theirs["scripts"]) == 2   # two chunks
