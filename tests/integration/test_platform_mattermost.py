"""Mattermost through the real gateway process against a local stand-in for the server
(`mattermost_standin.py`), with `tests/e2e/fake_provider.py` as the model.

What a Mattermost user lives through: a DM is answered once, with mentions disabled and an image
link as its bare URL; a post the WebSocket carries twice is answered once; a channel post without
`@hermes` is ignored and one with it is answered with the mention stripped; in thread mode the
answer nests under the post; a 429 is waited out and the post still arrives once; a file comes in
and goes out; a rejected token keeps Mattermost down and says why.
"""

import importlib.util
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from mattermost_standin import BOB_ID, DM, TOWN, StandIn

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_mm", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
TOKEN = "mm-test-token"
pytestmark = pytest.mark.platforms("posix")

type World = Callable[..., tuple[StandIn, Path, Path]]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    procs: list[subprocess.Popen[bytes]] = []
    closers: list[Callable[[], None]] = []

    def start(steps: list[dict[str, Any]], *, env: str = "", token: str = TOKEN) -> tuple[StandIn, Path, Path]:
        standin = StandIn(TOKEN)
        closers.append(standin.close)
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        home.mkdir()
        server = fake_provider.serve(steps, log)
        closers.append(server.shutdown)
        closers.append(server.server_close)
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"mattermost:\n  websocket_url: {standin.ws_url}\n")
        (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake\nMATTERMOST_TOKEN={token}\nMATTERMOST_URL={standin.url}\n"
                                   f"MATTERMOST_ALLOWED_USERS=aliceid00000000000000000aa,{BOB_ID}\n"
                                   f"MATTERMOST_HOME_CHANNEL={TOWN}\n{env}\n")
        environ = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "MATTERMOST_"))}
        environ |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=environ, cwd=home,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return standin, home, log

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=20)
    for close in reversed(closers):
        close()


def _log_has(home: Path, text: str, timeout: float = 30) -> str:
    deadline = time.monotonic() + timeout
    log = home / "logs" / "gateway.log"
    while time.monotonic() < deadline:
        if log.exists() and text in (found := log.read_text()):
            return found
        time.sleep(0.05)
    raise AssertionError(f"{text!r} never logged:\n" + (log.read_text() if log.exists() else ""))


def _ready(standin: StandIn, home: Path) -> None:
    _log_has(home, "mattermost connected as hermes")
    standin.wait(standin.connected)


def test_a_dm_is_answered_once_and_a_channel_needs_a_mention(world: World) -> None:
    # an image tag whose URL names no picture stays in the text, shown as its URL (`main`'s `format_message`)
    standin, home, _log = world([{"text": "see ![chart](https://example.com/c)"}, {"text": "in the channel"}])
    _ready(standin, home)
    asked = standin.user_posts("hello")
    standin.wait(lambda: standin.sent())
    reply = standin.sent()[0]
    assert reply["channel_id"] == DM and reply["message"] == "see https://example.com/c"
    assert reply["props"] == {"disable_mentions": True} and "root_id" not in reply
    assert standin.called("POST", r"/users/\w+/typing")
    standin.broadcast({"event": "posted", "data": {"channel_type": "D", "sender_name": "@alice",
                                                   "post": json.dumps(standin.posts[asked])}})
    standin.user_posts("nobody asked you", channel=TOWN, user=BOB_ID)
    standin.user_posts("@hermes what now?", channel=TOWN, user=BOB_ID)
    standin.wait(lambda: len(standin.sent()) >= 2)
    time.sleep(1.0)
    assert [p["message"] for p in standin.sent()] == ["see https://example.com/c", "in the channel"]
    requests = [json.loads(line) for line in _log.read_text().splitlines()]
    assert any("what now?" in json.dumps(r["body"]) and "@hermes" not in json.dumps(r["body"]) for r in requests)


def test_thread_mode_nests_the_answer_and_a_rate_limit_is_waited_out(world: World) -> None:
    standin, home, _log = world([{"text": "nested"}], env="MATTERMOST_REPLY_MODE=thread")
    _ready(standin, home)
    standin.refuse("POST", r"/posts", 429, {"message": "too many requests"}, {"Retry-After": "1"})
    began = time.monotonic()
    asked = standin.user_posts("@hermes start a thread", channel=TOWN)
    standin.wait(lambda: standin.sent())
    assert time.monotonic() - began >= 0.9
    time.sleep(1.0)
    assert [(p["message"], p["root_id"]) for p in standin.sent()] == [("nested", asked)]
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert f"agent:main:mattermost:channel:{TOWN}:{asked}" in keys


def test_a_file_comes_in_and_a_file_goes_out(world: World, tmp_path: Path) -> None:
    report = tmp_path / "report.pdf"
    report.write_bytes(b"%PDF-1.4 fake")
    standin, home, log = world([{"text": f"Done:\nMEDIA:{report}"}])
    _ready(standin, home)
    standin.user_posts("summarise", files=[("notes.txt", b"the secret word is mango", "text/plain")])
    standin.wait(lambda: any(p.get("file_ids") for p in standin.sent()))
    uploaded = standin.called("POST", r"/files")
    assert uploaded and uploaded[0] == {"channel_id": DM}
    requests = [json.loads(line) for line in log.read_text().splitlines()]
    told = [json.dumps(r["body"]) for r in requests]
    assert any("notes.txt" in body for body in told)   # as in `main`: a path note, the text is not inlined
    assert not any("mango" in body for body in told)


def test_a_rejected_token_keeps_mattermost_down(world: World) -> None:
    standin, home, _log = world([], token="wrong")
    text = _log_has(home, "Mattermost rejected the token")
    assert "check MATTERMOST_TOKEN" in text
    assert not standin.connected()
