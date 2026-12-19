"""`main`'s device cua-driver transport (tools/computer_use/cua_backend_device.py `_DeviceCuaSession`) driven
through a scripted computer, in `main`'s environment (b.sh's python):

    python tests/differential/main_cua_device.py < CASE_JSON > RESULT_JSON

CASE_JSON: {"cwd", "env", "temp_dir", "windows", "calls": [[tool, args], ...]}. Prints {"scripts": every script,
stdin and timeout (tokens normalised), "results": per call [structured content, isError, sha256 of the screenshot
or null] or ["error", message]}.
"""

import base64
import hashlib
import json
import sys

from cua_device_shell import Computer, normalised  # beside this file: the script's own directory is on sys.path
from terminal_backends.device import DeviceEnvironment
from tools.computer_use.cua_backend_device import _DeviceCuaSession


class Env:
    def __init__(self, computer: Computer) -> None:
        self.computer = computer

    def execute(self, script, cwd="", timeout=60, stdin_data=None, rewrite_compound_background=True):
        code, out = self.computer.run(script, timeout, stdin_data)
        return {"output": out, "returncode": code}

    def fetch_file(self, remote_path, local_dest, *, max_bytes):
        DeviceEnvironment.fetch_file(self, remote_path, local_dest, max_bytes=max_bytes)

    def can_run_unasked(self):
        return True


def main() -> None:
    case = json.load(sys.stdin)
    computer = Computer(case["cwd"], case["env"])
    env = Env(computer)
    session = _DeviceCuaSession(lambda: env, case["temp_dir"], "standard", windows=case["windows"])
    results = []
    try:
        for tool, args in case["calls"]:
            try:
                result = session.call_tool(tool, args, timeout=30.0)
            except Exception as exc:  # what the caller sees
                results.append(["error", normalised(str(exc))])
                continue
            shot = (result.get("images") or [None])[0]
            structured = result.get("structuredContent")
            if isinstance(structured, dict):
                structured = {k: v for k, v in structured.items() if k != "screenshot_file_path"}
            results.append([structured, result.get("isError"),
                            hashlib.sha256(base64.b64decode(shot)).hexdigest() if shot else None])
        session.stop()
    finally:
        computer.end()
    json.dump({"scripts": computer.scripts, "results": results}, sys.stdout)


if __name__ == "__main__":
    main()
