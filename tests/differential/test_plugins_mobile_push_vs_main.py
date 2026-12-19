"""A finished turn's push notification against `main`'s: the same sealed preview reaches the relay.

A profile `main` paired (relay URL and install key in its `.env`, the preview key in `plugin-data/hermes-mobile-push`)
with `main`'s catalog plugin installed and enabled. This tree runs a real desktop turn through its RPC server
(`python -m hermes.rpc --stdio`) with a scripted model; `main`'s plugin is handed the same finished turn through the
two hooks its turn finalizer calls (main_mobile_push.py, under b.sh). A stand-in relay records each `/notify`; the
preview is opened with the profile's key, and both sides must have sent the same notification: title, body
(markdown removed), kind, thread and routing fields, with the install key as the bearer and nothing readable
outside the sealed part. A turn on a platform whose app notifies natively (Telegram) sends nothing on either side,
nor does a reply that is only a silence marker.
"""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer

HERE = Path(__file__).resolve().parent
PLUGIN = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins")
              ) / "hermes-mobile-app-connector"
INSTALL_KEY = "I" * 43
PREVIEW_KEY = bytes(range(32))
REPLY = "**Done.** The disk is at `61%` — see [the report](https://example.test/r)."
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set"),
              pytest.mark.skipif(not (PLUGIN / "plugin.yaml").is_file(), reason="no hermes-official-plugins checkout")]


class Relay:
    def __init__(self) -> None:
        self.received: list[tuple[str, dict[str, Any]]] = []
        self.paths: list[str] = []   # every post's path (notifications and Live Activity reports)
        self.arrived = threading.Event()
        relay = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status": "sent", "delivered": 1}')
                relay.paths.append(self.path)
                if self.path == "/notify":  # the Live Activity's reports go to /activity
                    relay.received.append((self.headers.get("Authorization", ""), body))
                    relay.arrived.set()

            def log_message(self, *_args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture
def relay() -> Iterator[Relay]:
    server = Relay()
    yield server
    server.server.shutdown()
    server.server.server_close()


def _paired(home: Path, relay: Relay) -> None:
    home.mkdir(parents=True, exist_ok=True)
    key = home / "plugin-data" / "hermes-mobile-push" / "preview_key"
    key.parent.mkdir(parents=True)
    key.write_text(base64.b64encode(PREVIEW_KEY).decode())
    (home / ".env").write_text(f"HERMES_MOBILE_PUSH_RELAY_URL={relay.url}\n"
                               f"HERMES_MOBILE_PUSH_INSTALL_KEY={INSTALL_KEY}\nOPENAI_API_KEY=sk-fake\n")
    shutil.copytree(PLUGIN, home / "plugins" / "hermes-mobile-app-connector",
                    ignore=shutil.ignore_patterns("tests", "__pycache__"))


def opened(sent: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    """The notification as the phone reads it: the bearer, the public fields and the opened preview, with what
    changes per run (times, keyed ids, the turn's own id) left out."""
    bearer, public = sent
    hermes = dict(public["hermes"])
    sealed = hermes.pop("sealed")
    data = base64.b64decode(sealed["data"])
    aad = ("hermes-preview-v1:" + hashlib.sha256(INSTALL_KEY.encode()).hexdigest()).encode()
    private = json.loads(AESGCM(PREVIEW_KEY).decrypt(data[:12], data[12:], aad))
    private.pop("issued_at")
    private["hermes"].pop("turn_id", None)
    hermes.pop("event_id")
    return {"bearer": bearer, "public": {**public, "hermes": hermes}, "private": private}


def _main(tmp_path: Path, relay: Relay, session_id: str, platform: str, reply: str, *,
          attended: bool = False) -> list[dict[str, Any]]:
    """`main`'s connector told the turn ended; *attended*: as `main`'s gateway tells it of a turn a client
    connection sent (this tree's test client, which names no kind `main` knows, its message the only input seen)."""
    home = tmp_path / f"main-{platform}"
    _paired(home, relay)
    prefix = os.environ["HERMES_BASELINE"].split()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    env.update(BENCH_HOME=str(home), HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(tmp_path / "rt"),
               HERMES_MOBILE_PUSH_RELAY_URL=relay.url, HERMES_MOBILE_PUSH_INSTALL_KEY=INSTALL_KEY)
    before = len(relay.received)
    client = {"name": "e2e"}
    case = {"session_id": session_id, "platform": platform, "reply": reply, "turn_client": client,
            "connections": [{"identity": client, "actions": [{"input": True}]}], "settings": {}}
    driver = ([str(HERE / "main_mobile_presence.py"), str(PLUGIN), json.dumps(case)] if attended else
              [str(HERE / "main_mobile_push.py"), str(PLUGIN), session_id, platform, reply])
    done = subprocess.run([*prefix, *driver], env=env, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    return [opened(sent) for sent in relay.received[before:]]


def _ours(tmp_path: Path, relay: Relay, session_id: str, source: str, reply: str, *,
          expect: bool) -> list[dict[str, Any]]:
    home = tmp_path / f"ours-{source}"
    _paired(home, relay)
    model = fake_provider.serve([{"text": reply}], tmp_path / f"model-{source}.jsonl")
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\nmodel:\n  provider: custom\n"
                                      f"  default: fake\n  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home), "TZ": "UTC"}
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=tmp_path)
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout

    def send(text: str) -> None:
        stdin.write(text.encode() + b"\n")
        stdin.flush()

    before = len(relay.received)
    relay.arrived.clear()
    try:
        peer = Peer(send, lambda timeout: stdout.readline().decode())
        peer.call("hello", {"protocol": 1, "client": "e2e"})
        peer.call("session.follow", {"session": session_id})
        peer.call("turn.send", {"session": session_id, "request": "r1", "text": "How is the disk?",
                                "create": {"source": source}})
        assert peer.until("turn.finished", timeout=120)["event"]["outcome"] == "answered"
        if expect:
            assert relay.arrived.wait(60), "no notification reached the relay"
    finally:
        stdin.close()
        proc.wait(timeout=60)  # the plugin's hooks and its delivery thread finish before the server exits
        model.shutdown()
        model.server_close()
    return [opened(sent) for sent in relay.received[before:]]


def test_a_desktop_turns_reply_notifies_as_with_main(tmp_path: Path, relay: Relay) -> None:
    theirs = _main(tmp_path, relay, "chat-1", "desktop", REPLY, attended=True)
    ours = _ours(tmp_path, relay, "chat-1", "desktop", REPLY, expect=True)
    assert len(theirs) == 1 and ours == theirs
    assert theirs[0]["public"]["hermes"]["desktop_active"] is False   # the test client is no computer
    assert theirs[0]["private"]["body"] == "Done. The disk is at 61% — see the report."
    assert theirs[0]["bearer"] == f"Bearer {INSTALL_KEY}"
    assert REPLY not in json.dumps(theirs[0]["public"])


@pytest.mark.parametrize(("platform", "reply"), [("telegram", REPLY), ("desktop", "[SILENT]")])
def test_what_does_not_notify(tmp_path: Path, relay: Relay, platform: str, reply: str) -> None:
    assert _main(tmp_path, relay, "chat-2", platform, reply) == []
    if platform == "desktop":
        assert _ours(tmp_path, relay, "chat-2", platform, reply, expect=False) == []
