"""A stand-in for llama.cpp's `llama-server` in router mode, packed into the engine archive the tests install.

It answers what Hermes asks of the real router: `--help` (which flags this build has), `/health`, the
model listing read once at start from `--models-dir` (as the real router does), load on a chat to an
unloaded model (`--models-autoload`), unload, and `/props` for a loaded model's window. Every request
but `/health` needs the key. At start it writes what it was given (argv, environment names, the key)
to `$FAKE_LLAMA_RECORD`, so a test can check how Hermes launched it.
"""

import json
import os
import re
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HELP = """usage: llama-server [options]
  --host HOST            ip address to listen
  --port PORT            port to listen
  --api-key KEY          API key to use for authentication
  --api-key-file FNAME   path to file containing API keys
  --models-dir PATH      directory containing models for the router server
  --models-max N         maximum number of models to load simultaneously
  --models-autoload      automatically load models when requested
  --no-ui                disable the web UI
"""


def flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None


def main(argv: list[str]) -> int:
    if "--help" in argv:
        print(HELP)
        return 0
    key = flag(argv, "--api-key")
    key_file = flag(argv, "--api-key-file")
    if key_file is not None:
        key = Path(key_file).read_text(encoding="utf-8").splitlines()[0]
    models_dir = Path(flag(argv, "--models-dir") or ".")
    record = os.environ.get("FAKE_LLAMA_RECORD")
    if record:
        Path(record).write_text(json.dumps({"argv": argv, "env": sorted(os.environ), "key": key, "pid": os.getpid()}))
    names = sorted({re.sub(r"-\d{5}-of-\d{5}$", "", p.stem) for p in models_dir.glob("*.gguf")})
    states = dict.fromkeys(names, "unloaded")
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def reply(self, status: int, body: object) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self) -> bool:
            if self.headers.get("Authorization") == f"Bearer {key}":
                return True
            self.reply(401, {"error": "unauthorized"})
            return False

        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            if parts.path == "/health":
                self.reply(200, {"status": "ok"})
                return
            if not self.authorized():
                return
            if parts.path == "/models":
                with lock:
                    rows = [{"id": name, "status": {"value": state}} for name, state in states.items()]
                self.reply(200, {"data": rows})
            elif parts.path == "/props":
                model = parse_qs(parts.query).get("model", [""])[0]
                with lock:
                    loaded = states.get(model) == "loaded"
                if loaded:
                    self.reply(200, {"default_generation_settings": {"n_ctx": 65536}})
                else:
                    self.reply(400, {"error": "model is not loaded"})
            else:
                self.reply(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self.authorized():
                return
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            model = str(body.get("model", ""))
            with lock:
                known = model in states
                if known and self.path in ("/models/load", "/v1/chat/completions"):
                    states[model] = "loaded"
                elif known and self.path == "/models/unload":
                    states[model] = "unloaded"
            if not known:
                self.reply(400, {"error": f"unknown model {model}"})
            elif self.path == "/v1/chat/completions":
                self.reply(200, {"choices": [{"message": {"role": "assistant", "content": "Paris"}}]})
            else:
                self.reply(200, {"success": True})

    server = ThreadingHTTPServer((flag(argv, "--host") or "127.0.0.1", int(flag(argv, "--port") or 0)), Handler)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    server.serve_forever()
    server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
