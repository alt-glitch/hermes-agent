"""Record main's backend answers on an empty home: the backdrop the fake answers from.

Run inside main's Python environment (it imports main's `hermes_cli.web_server`), with HERMES_HOME
pointing at a fresh, empty directory:

    BENCH_HOME=<empty dir> BENCH_CWD=<dir> /home/dev/workspaces/_refs/b.sh <main venv python> -I \
        scripts/contracts/desktop/main/record.py <requests.json> <backdrop.json>

`requests.json` lists what to record: {"rest": ["/api/path?query", ...], "rpc": [["method", {params}], ...]}.
REST answers are keyed by the exact path asked; RPC answers by method, or by method and parameters
when the entry carries a third element "exact" (`<method> <params as sorted-key JSON>`). Machine-specific strings (the
home directory, the working directory, the Python executable's tree) are replaced by fixed ones so
the file is the same on every machine.
"""

import json
import os
from socket import gethostname
import sys
from pathlib import Path

from starlette.testclient import TestClient

import hermes_cli.web_server as web

FIXED_HOME = "/home/user/.hermes"
FIXED_CWD = "/home/user"
# The judge's clock start (contracts: 2026-12-01T12:00:00Z), for recorded timestamps.
FIXED_EPOCH = 1796126400
# Numbers that describe the recording machine, not the product: fixed values.
MACHINE_NUMBERS = ("_mb", "_percent", "pid")


def normalize(value, replacements, key=""):
    if isinstance(value, str):
        for old, new in replacements:
            value = value.replace(old, new)
        if key in ("install_id", "replay_epoch"):
            return "00000000000000000000000000000000"
        if key == "browser" and value.startswith("/"):
            return "/usr/bin/chromium"
        return value
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        if key.endswith(MACHINE_NUMBERS):
            return 1024
        if 1.6e9 < value < 2.2e9:
            return FIXED_EPOCH
        if 1.6e12 < value < 2.2e12:
            return FIXED_EPOCH * 1000
        return value
    if isinstance(value, list):
        return [normalize(item, replacements, key) for item in value]
    if isinstance(value, dict):
        return {name: normalize(item, replacements, name) for name, item in value.items()}
    return value


def main() -> None:
    requests = json.loads(Path(sys.argv[1]).read_text())
    out_path = Path(sys.argv[2])
    home = os.environ["HERMES_HOME"]
    replacements = sorted(
        [
            (home, FIXED_HOME),
            (str(Path(home).resolve()), FIXED_HOME),
            (os.getcwd(), FIXED_CWD),
            (str(Path(sys.executable).parent.parent), "/opt/hermes/venv"),
            (str(Path(web.__file__).resolve().parent.parent), "/opt/hermes"),
            (str(Path.home()), "/home/user"),
            (gethostname(), "hermes-host"),
        ],
        key=lambda pair: -len(pair[0]),
    )
    client = TestClient(web.app, base_url="http://127.0.0.1")
    headers = {web._SESSION_HEADER_NAME: web._SESSION_TOKEN}
    backdrop = {"rest": {}, "rpc": {}}

    for path in requests.get("rest", []):
        response = client.get(path, headers=headers)
        try:
            body = response.json()
        except ValueError:
            body = response.text
        backdrop["rest"][path] = {"status": response.status_code, "body": normalize(body, replacements)}

    with client.websocket_connect(f"/api/ws?token={web._SESSION_TOKEN}") as socket:
        ready = json.loads(socket.receive_text())
        backdrop["ready"] = normalize(ready.get("params", {}).get("payload", {}), replacements)
        for index, (method, params, *flags) in enumerate(requests.get("rpc", [])):
            request_id = f"r{index}"
            socket.send_text(json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}))
            while True:
                frame = json.loads(socket.receive_text())
                if frame.get("id") == request_id:
                    break
            entry = {"result": frame["result"]} if "result" in frame else {"error": frame.get("error")}
            # `exact`: the answer depends on the parameters, so it is stored under them too.
            key = f"{method} {json.dumps(params, sort_keys=True)}" if "exact" in flags else method
            backdrop["rpc"][key] = normalize(entry, replacements)

    out_path.write_text(json.dumps(backdrop, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    print(f"recorded {len(backdrop['rest'])} REST paths and {len(backdrop['rpc'])} RPC methods to {out_path}")


if __name__ == "__main__":
    main()
