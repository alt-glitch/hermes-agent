"""A stand-in for the Photon sidecar process, run by the gateway in place of `node index.mjs`.

The test points `PHOTON_NODE_BIN` at a wrapper that runs this file; the gateway then starts it as
it starts the real sidecar (argv `[node, <dir>/index.mjs]`, `PHOTON_SIDECAR_PORT`/`_TOKEN` in the
environment, stdin held open) and talks to it over the same loopback API (`sidecar/index.mjs`'s
header): `GET /inbound` NDJSON with blank-line heartbeats, `POST /healthz`, `/send`, `/send-richlink`,
`/send-attachment`, `/typing`, `/react`, `/unreact`, `/shutdown`, all behind
`X-Hermes-Sidecar-Token`. Event shapes are those `main`'s sidecar normalised from spectrum-ts
(`plugins/platforms/photon/sidecar/index.mjs:433-666`).

The test drives it through a folder (`PHOTON_STANDIN_DIR`): every `inbox/*.json` is one event
streamed to the reader, oldest name first; each call is appended to `calls.jsonl`; `refuse.json`
(`{"path", "status", "body"}`) answers the next call to that path with that error; a file `drop`
ends the current `/inbound` stream; `PHOTON_STANDIN_REFUSE=1` exits 78 at start, as the real
sidecar does when Photon refuses the project credentials.
"""
from __future__ import annotations

import itertools
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

FOLDER = Path(os.environ["PHOTON_STANDIN_DIR"])
TOKEN = os.environ["PHOTON_SIDECAR_TOKEN"]
IDS = itertools.count(1)
LOCK = threading.Lock()


def record(path: str, body: Any) -> None:
    with LOCK, (FOLDER / "calls.jsonl").open("a") as out:
        out.write(json.dumps({"path": path, "body": body}) + "\n")


def refusal(path: str) -> tuple[int, dict[str, Any]] | None:
    spec = FOLDER / "refuse.json"
    with LOCK:
        if not spec.exists():
            return None
        wanted = json.loads(spec.read_text())
        if wanted["path"] != path:
            return None
        spec.unlink()
    return wanted["status"], wanted["body"]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return None

    def answer(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authorised(self) -> bool:
        if self.headers.get("X-Hermes-Sidecar-Token") == TOKEN:
            return True
        self.answer(401, {"ok": False, "error": "unauthorized"})
        return False

    def do_GET(self) -> None:
        if not self.authorised():
            return
        if self.path != "/inbound":
            self.answer(404, {"ok": False})
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        (FOLDER / "drop").unlink(missing_ok=True)
        record("GET /inbound", None)
        inbox, done = FOLDER / "inbox", FOLDER / "done"
        beat = time.monotonic()
        while True:
            if (FOLDER / "drop").exists():
                (FOLDER / "drop").unlink(missing_ok=True)
                return
            for item in sorted(inbox.glob("*.json")):
                self.wfile.write(item.read_bytes().strip() + b"\n")
                self.wfile.flush()
                item.rename(done / item.name)
            if time.monotonic() - beat > 2:
                self.wfile.write(b"\n")
                self.wfile.flush()
                beat = time.monotonic()
            time.sleep(0.05)

    def do_POST(self) -> None:
        if not self.authorised():
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/healthz":
            self.answer(200, {"ok": True, "stream": {"state": "healthy", "ok": True}})
            return
        record(self.path, body)
        if self.path == "/shutdown":
            self.answer(200, {"ok": True})
            threading.Timer(0.05, lambda: os._exit(0)).start()
            return
        refused = refusal(self.path)
        if refused is not None:
            self.answer(*refused)
            return
        if self.path in ("/send", "/send-richlink", "/send-attachment"):
            self.answer(200, {"ok": True, "messageId": f"out-{next(IDS)}"})
        elif self.path == "/react":
            self.answer(200, {"ok": True, "reactionId": f"r-{next(IDS)}"})
        else:
            self.answer(200, {"ok": True})


def main() -> None:
    if os.environ.get("PHOTON_STANDIN_REFUSE") == "1":
        print('photon-sidecar: Photon refused the project credentials: 401 UNAUTHORIZED', flush=True)
        sys.exit(78)
    (FOLDER / "inbox").mkdir(parents=True, exist_ok=True)
    (FOLDER / "done").mkdir(parents=True, exist_ok=True)
    with LOCK, (FOLDER / "started.jsonl").open("a") as out:
        out.write(json.dumps({"argv": sys.argv[1:], "watch": os.environ.get("PHOTON_SIDECAR_WATCH_STDIN"),
                              "project": os.environ.get("PHOTON_PROJECT_ID")}) + "\n")
    server = ThreadingHTTPServer(("127.0.0.1", int(os.environ["PHOTON_SIDECAR_PORT"])), Handler)
    server.daemon_threads = True

    def watch_stdin() -> None:   # the gateway holds our stdin: its end means stop, as for the real sidecar
        sys.stdin.buffer.read()
        os._exit(0)

    threading.Thread(target=watch_stdin, daemon=True).start()
    print("photon-sidecar: listening", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
