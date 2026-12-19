"""The mobile connector's Live Activity reports against `main`'s (push/activity.py, hermes-mobile-app-connector 2.0.3).

The reporter: the scripted scenarios of mobile_activity.py (a turn's life with the detail and heartbeat pacing, a wait
on the person, an old relay and a refused report left alone for an hour, retries and the idle that follows an
unanswered report, a turn moved by a compression, a new turn in the session, silent turns dropped and resumed,
profiles and installs apart, the 32-agent cap, no relay) run on `main`'s reporter under b.sh and on this tree's, each
on a clock the script moves; every post (relay, time, snapshot) and every wait must be equal.

The wiring: a real desktop turn through this tree's RPC server, whose scripted model reads a file and asks a question,
reports to a stand-in relay what `main`'s reporter reports for the same moments: the agent appears (keyed by the
install key, never by its session id), waits on the person while the question is open, works again once it is
answered, and the snapshot after the turn says idle.
"""

import hashlib
import hmac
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
from hermes_plugin import testing
from tests.differential.mobile_activity import RELAY, SCENARIOS, run
from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PLUGIN = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins")
              ) / "hermes-mobile-app-connector"
INSTALL_KEY = RELAY[1]  # the scenarios' install key, so the opaque keys compare
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set"),
              pytest.mark.skipif(not (PLUGIN / "plugin.yaml").is_file(), reason="no hermes-official-plugins checkout")]
LOADED = testing.load(REPO / "plugins" / "hermes-mobile-app-connector")


def _ours_tracker(clock: Any, wall: Any, post: Any) -> Any:
    from importlib import import_module

    return import_module(f"{LOADED.package}.activity").Tracker(clock=clock, wall=wall, post=post, worker=False)


@pytest.fixture(scope="module")
def mains(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    out = tmp_path_factory.mktemp("main-activity") / "main.json"
    prefix = os.environ["HERMES_BASELINE"].split()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    env.update(BENCH_HOME=str(out.parent), HERMES_HOME=str(out.parent))
    done = subprocess.run([*prefix, str(HERE / "main_mobile_activity.py"), str(PLUGIN), str(out)], env=env,
                          capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(out.read_text())


@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_the_reporter_posts_what_mains_posts(mains: dict[str, Any], scenario: str) -> None:
    ours = run(SCENARIOS[scenario], _ours_tracker)
    assert ours == mains[scenario], json.dumps({"ours": ours, "main": mains[scenario]}, indent=1)
    assert any("snapshot" in entry for entry in ours) or scenario == "nothing is tracked without a relay"


class Relay:
    def __init__(self) -> None:
        self.activity: list[dict[str, Any]] = []
        self.idle = threading.Event()
        relay = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/activity":
                    assert self.headers["Authorization"] == f"Bearer {INSTALL_KEY}"
                    relay.activity.append(body)
                    if relay.activity[0]["agents"] and not body["agents"]:
                        relay.idle.set()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status": "sent", "delivered": 1}')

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


def _key(kind: str, value: str) -> str:
    return hmac.new(INSTALL_KEY.encode(), f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()[:16]


def test_a_desktop_turn_reports_its_moments_as_mains_reporter_does(tmp_path: Path, relay: Relay,
                                                                   mains: dict[str, Any]) -> None:
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    (work / "notes.txt").write_text("hello\n")
    steps = [{"tool_calls": [{"name": "read_file", "arguments": {"path": str(work / "notes.txt")}}]},
             {"tool_calls": [{"name": "clarify", "arguments": {"questions": [{"question": "Which colour?"}]}}]},
             {"text": "Done."}]
    model = fake_provider.serve(steps, tmp_path / "model.jsonl")
    # A profile `main` paired: its catalog plugin installed (the shipped port stands in for it), the relay set.
    shutil.copytree(PLUGIN, home / "plugins" / "hermes-mobile-app-connector",
                    ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (home / ".env").write_text(f"HERMES_MOBILE_PUSH_RELAY_URL={relay.url}\n"
                               f"HERMES_MOBILE_PUSH_INSTALL_KEY={INSTALL_KEY}\nOPENAI_API_KEY=sk-fake\n")
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\nmodel:\n"
                                      "  provider: custom\n  default: fake\n"
                                      f"  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home), "TZ": "UTC"}
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=work)
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout

    def send(text: str) -> None:
        stdin.write(text.encode() + b"\n")
        stdin.flush()

    try:
        peer = Peer(send, lambda timeout: stdout.readline().decode())
        peer.call("hello", {"protocol": 1, "client": "e2e"})
        peer.call("session.follow", {"session": "chat-a"})
        peer.call("turn.send", {"session": "chat-a", "request": "r1", "text": "Read my notes.",
                                "create": {"source": "desktop"}})
        prompt = peer.until("prompt.opened", timeout=120)["event"]["prompt"]
        peer.call("turn.respond", {"session": "chat-a", "prompt": prompt["id"],
                                   "answer": {"kind": "clarify", "answers": {"q0": "blue"}}})
        assert peer.until("turn.finished", timeout=120)["event"]["outcome"] == "answered"
        assert relay.idle.wait(60), f"no idle snapshot: {relay.activity}"
    finally:
        stdin.close()
        proc.wait(timeout=60)
        model.shutdown()
        model.server_close()
    essentials = [[(a["session_key"], a["attention"]) for a in snapshot["agents"]] for snapshot in relay.activity]
    agent = _key("session", "chat-a")
    assert essentials == [[(agent, False)], [(agent, True)], [(agent, False)], []]
    first = relay.activity[0]
    assert first["v"] == 1 and first["ttl_seconds"] == 300 and first["profile_key"] == _key("profile", "default")
    assert "chat-a" not in json.dumps(relay.activity) and "Which colour" not in json.dumps(relay.activity)
    assert [s["seq"] for s in relay.activity] == list(range(1, len(relay.activity) + 1))

    # `main`'s reporter fed the same moments posts the same essentials.
    theirs = [[(a["session_key"], a["attention"]) for a in entry["snapshot"]["agents"]]
              for entry in mains["a desktop turn's moments"] if "snapshot" in entry]
    assert theirs == essentials


def test_a_one_shot_turn_is_not_on_the_activity(tmp_path: Path, relay: Relay) -> None:
    """`hermes -z` is a one-shot run (main's `_UNATTENDED_SOURCES`): nobody watches it on the phone."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    (work / "notes.txt").write_text("hello\n")
    read = {"tool_calls": [{"name": "read_file", "arguments": {"path": str(work / "notes.txt")}}]}
    model = fake_provider.serve([read, {"text": "Done."}], tmp_path / "model.jsonl")
    shutil.copytree(PLUGIN, home / "plugins" / "hermes-mobile-app-connector",
                    ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (home / ".env").write_text(f"HERMES_MOBILE_PUSH_RELAY_URL={relay.url}\n"
                               f"HERMES_MOBILE_PUSH_INSTALL_KEY={INSTALL_KEY}\nOPENAI_API_KEY=sk-fake\n")
    (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\nmodel:\n"
                                      "  provider: custom\n  default: fake\n"
                                      f"  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home), "TZ": "UTC"}
    try:
        done = subprocess.run([str(Path(sys.executable).parent / "hermes"), "-z", "Read my notes."], env=env,
                              cwd=work, capture_output=True, text=True, timeout=180, check=False)
    finally:
        model.shutdown()
        model.server_close()
    assert done.returncode == 0, done.stderr
    assert relay.activity == []
