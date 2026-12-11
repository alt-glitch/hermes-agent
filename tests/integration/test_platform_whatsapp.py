"""WhatsApp through the real gateway process, which starts the stand-in bridge
(`whatsapp_bridge_standin.mjs`, the bridge's command line and HTTP routes) as it starts the real one,
with `tests/e2e/fake_provider.py` as the model.

What a WhatsApp user sees: the answer arrives once, in WhatsApp markup, quoting their message, also
when the bridge delivers the message again; a person WhatsApp names by LID keeps the conversation
their phone number keys (`main`'s stored key); a group message without a mention is ignored when
mentions are required and a mention is answered in the group without the bot's number in the text;
a bridge not yet connected to WhatsApp is waited out and the message still arrives once; a bridge
that dies is started again; an unpaired account, or one that needs a passkey, keeps WhatsApp down
and says why; pictures reach the model and files go out natively.
"""
from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from whatsapp_standin import BOT, SCRIPT, StandIn, free_port

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_wa", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
PHONE, LID = "15551234567", "99990001234"
pytestmark = pytest.mark.platforms("posix")

type World = Callable[..., tuple[StandIn, Path, Path]]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    procs: list[subprocess.Popen[bytes]] = []
    closers: list[Callable[[], object]] = []

    def start(steps: list[dict[str, Any]], *, block: str = "", env: str = "", paired: bool = True,
              exit_code: int | None = None) -> tuple[StandIn, Path, Path]:
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        session = home / "platforms" / "whatsapp" / "session"
        session.mkdir(parents=True)
        if paired:
            (session / "creds.json").write_text("{}")
        (session / f"lid-mapping-{PHONE}.json").write_text(json.dumps(LID))
        (session / f"lid-mapping-{LID}_reverse.json").write_text(json.dumps(PHONE))
        if exit_code is not None:
            (session / "standin-exit").write_text(str(exit_code))
        port = free_port()
        server = fake_provider.serve(steps, log)
        closers.append(lambda: (server.shutdown(), server.server_close()))
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"whatsapp:\n  bridge_script: {SCRIPT}\n  bridge_port: {port}\n{block}")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake\nWHATSAPP_ENABLED=true\nWHATSAPP_MODE=bot\n"
                                   f"WHATSAPP_ALLOWED_USERS={PHONE}\nWHATSAPP_HOME_CHANNEL={PHONE}\n{env}")
        environ = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "WHATSAPP_"))}
        environ |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=environ, cwd=home,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return StandIn(port), home, log

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=20)
    for close in reversed(closers):
        close()


def _log_says(home: Path, words: str, timeout: float = 30) -> str:
    log = home / "logs" / "gateway.log"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if log.exists() and words in (text := log.read_text()):
            return text
        time.sleep(0.05)
    raise AssertionError(f"gateway.log never said {words!r}:\n" + (log.read_text() if log.exists() else ""))


def _turns(log: Path) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [body for line in log.read_text().splitlines() if (body := json.loads(line)["body"]).get("tools")]


def _last_user(body: dict[str, Any]) -> Any:
    return [m for m in body["messages"] if m["role"] == "user"][-1]["content"]


def test_a_dm_is_answered_once_in_whatsapp_markup(world: World) -> None:
    standin, home, _log = world([{"text": "**Hello** there, ~~old~~ `x*y*z`\n# Plan"}, {"text": "second"}],
                               block="  send_read_receipts: true\n")
    _log_says(home, "whatsapp connected as")
    asked = standin.says("hi there", chat=f"{LID}@lid", sender=f"{PHONE}@s.whatsapp.net")
    standin.wait(standin.sent)
    reply = standin.sent()[0]
    assert reply == {"chatId": f"{PHONE}@s.whatsapp.net", "message": "*Hello* there, ~old~ `x*y*z`\n*Plan*",
                     "replyTo": asked}
    standin.push(standin.event("hi there", chat=f"{LID}@lid", sender=f"{PHONE}@s.whatsapp.net", message_id=asked))
    standin.says("and again", chat=f"{PHONE}@s.whatsapp.net")
    standin.wait(lambda: len(standin.sent()) >= 2)
    time.sleep(0.5)
    assert [m["message"] for m in standin.sent()] == [reply["message"], "second"]
    assert all(call["authorized"] for call in standin.calls())
    assert standin.calls("/typing") and standin.calls("/read")[0]["body"]["key"]["id"] == asked
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert [key for key in keys if key.startswith("agent:")] == [f"agent:main:whatsapp:dm:{PHONE}"]
    env = standin.env()
    assert "OPENAI_API_KEY" not in env and env["WHATSAPP_MODE"] == "bot" and env["WHATSAPP_DM_POLICY"] == "pairing"
    assert env["WHATSAPP_ALLOWED_USERS"] == PHONE and env["HERMES_IMAGE_CACHE_DIR"] == str(home / "cache" / "images")
    session = home / "platforms" / "whatsapp" / "session"
    token = session / ".bridge-token"
    assert token.stat().st_mode & 0o777 == 0o600 and env["HERMES_WHATSAPP_BRIDGE_TOKEN"] == token.read_text()
    pid, _start, port = (session / "bridge.pid").read_text().split("\n")
    assert int(port) == standin.port and int(pid) > 0


def test_groups_need_a_mention_when_configured(world: World) -> None:
    standin, home, log = world([{"text": "group answer"}],
                               block="  group_policy: open\n  require_mention: true\n")
    _log_says(home, "whatsapp connected as")
    group = "120363001234567890@g.us"
    standin.says("just chatting", chat=group, sender=f"{PHONE}@s.whatsapp.net", group=True)
    standin.says("@15550001111, what is up?", chat=group, sender=f"{PHONE}@s.whatsapp.net", group=True,
                 mentionedIds=[BOT.replace(":7", "")])
    standin.wait(standin.sent)
    time.sleep(0.5)
    assert [(m["chatId"], m["message"]) for m in standin.sent()] == [(group, "group answer")]
    assert _last_user(_turns(log)[0]) == "what is up?"
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert f"agent:main:whatsapp:group:{group}:{PHONE}" in keys


def test_a_bridge_not_yet_connected_is_waited_out(world: World) -> None:
    standin, home, _log = world([{"text": "made it"}])
    _log_says(home, "whatsapp connected as")
    standin.fail("/send", 503, {"error": "Not connected to WhatsApp"})
    standin.says("hello?")
    standin.wait(lambda: len(standin.calls("/send")) >= 2)
    time.sleep(1.0)
    assert [call["body"]["message"] for call in standin.calls("/send")] == ["made it", "made it"]
    assert len(standin.calls("/send")) == 2


def test_a_bridge_that_dies_is_started_again(world: World) -> None:
    standin, home, _log = world([{"text": "still here"}])
    _log_says(home, "whatsapp connected as")
    pidfile = home / "platforms" / "whatsapp" / "session" / "bridge.pid"
    first = int(pidfile.read_text().split("\n")[0])
    os.kill(first, signal.SIGKILL)
    standin.wait(lambda: pidfile.exists() and int(pidfile.read_text().split("\n")[0]) != first and standin.up())
    standin.says("are you there?")
    standin.wait(standin.sent)
    assert standin.sent()[0]["message"] == "still here"


def test_an_unpaired_account_stays_down_and_says_why(world: World) -> None:
    standin, home, _log = world([], paired=False)
    text = _log_says(home, "whatsapp stays down")
    assert "WhatsApp enabled but not paired — pair from the dashboard or run `hermes whatsapp`." in text
    assert not standin.up()


def test_a_passkey_demand_keeps_whatsapp_down(world: World) -> None:
    _standin, home, _log = world([], exit_code=78)
    text = _log_says(home, "whatsapp stays down")
    assert "WhatsApp requires passkey verification" in text


def test_pictures_reach_the_model_and_files_go_out(world: World, tmp_path: Path) -> None:
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    standin, home, log = world([{"text": "a cat"}, {"text": f"Here it is:\nMEDIA:{chart}"}])
    _log_says(home, "whatsapp connected as")
    images = home / "cache" / "images"
    images.mkdir(parents=True, exist_ok=True)
    picture = images / "img_abc123.jpg"
    picture.write_bytes(b"\xff\xd8\xff\xe0fakejpeg")
    standin.says("what is this?", hasMedia=True, mediaType="image", mime="image/jpeg",
                 mediaUrls=[str(picture), "/etc/passwd"])
    standin.wait(standin.sent)
    # The picture is fetched into the media cache and staged as the turn's attachment (the model's side
    # of attachments belongs to the agent); a path outside the cache is never read.
    staged = [path for path in (home / "attachments").rglob("img_*.jpg")]
    assert len(staged) == 1 and staged[0].read_bytes() == picture.read_bytes()
    assert "/etc/passwd" not in json.dumps(_turns(log)[0])
    standin.says("draw one")
    media = standin.wait(lambda: [b for b in standin.sent() if "filePath" in b])
    assert media[0] == {"chatId": f"{PHONE}@s.whatsapp.net", "filePath": str(chart), "mediaType": "image"}


def test_the_bridge_dies_with_the_gateway(world: World) -> None:
    """However the gateway goes (here SIGKILL, so it cleans nothing up), its bridge does not stay behind
    holding the port and the WhatsApp session."""
    standin, home, _log = world([])
    _log_says(home, "whatsapp connected as")
    bridge = int((home / "platforms" / "whatsapp" / "session" / "bridge.pid").read_text().split("\n")[0])
    gateway = int(json.loads((home / "gateway.pid").read_text())["pid"])
    os.kill(gateway, signal.SIGKILL)

    def gone() -> bool:
        try:
            os.kill(bridge, 0)
        except ProcessLookupError:
            return True
        return Path(f"/proc/{bridge}/stat").exists() and Path(f"/proc/{bridge}/stat").read_text().split()[2] == "Z"

    standin.wait(gone, timeout=10)
    assert not standin.up()
