"""WhatsApp Cloud API through the real gateway process, against a local stand-in for the Graph API
(`whatsapp_cloud_standin.py`), with this test playing Meta's webhook deliveries and
`tests/e2e/fake_provider.py` as the model.

What a WhatsApp Business user sees: Meta's subscription handshake succeeds only with the verify
token; a message is answered once, in WhatsApp markup, quoting it, also when Meta delivers the same
webhook again; an unsigned or wrongly signed delivery is refused and answers nothing; a rate limit is
waited out and the answer arrives once; buttons are native and a tap acts as the button; pictures are
fetched by id and files go out by upload; a rejected access token keeps the platform down and says why.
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
from whatsapp_cloud_standin import PHONE_ID, StandIn, deliver, get, wait
from whatsapp_standin import free_port

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_wac", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
TOKEN, SECRET, VERIFY = "EAAG-test-token", "app-secret", "verify-me"
pytestmark = pytest.mark.platforms("posix")

type World = Callable[..., tuple[StandIn, int, Path, Path]]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    procs: list[subprocess.Popen[bytes]] = []
    closers: list[Callable[[], object]] = []

    def start(steps: list[dict[str, Any]], *, token: str = TOKEN, env: str = "") -> tuple[StandIn, int, Path, Path]:
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        home.mkdir()
        standin = StandIn(TOKEN)
        closers.append(standin.close)
        server = fake_provider.serve(steps, log)
        closers.append(lambda: (server.shutdown(), server.server_close()))
        port = free_port()
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"whatsapp_cloud:\n  graph_base_url: {standin.url}\n")
        (home / ".env").write_text(
            f"OPENAI_API_KEY=sk-fake\nWHATSAPP_CLOUD_PHONE_NUMBER_ID={PHONE_ID}\nWHATSAPP_CLOUD_ACCESS_TOKEN={token}\n"
            f"WHATSAPP_CLOUD_APP_SECRET={SECRET}\nWHATSAPP_CLOUD_VERIFY_TOKEN={VERIFY}\n"
            f"WHATSAPP_CLOUD_WEBHOOK_HOST=127.0.0.1\nWHATSAPP_CLOUD_WEBHOOK_PORT={port}\n"
            f"WHATSAPP_CLOUD_ALLOWED_USERS=15551234567\nWHATSAPP_CLOUD_HOME_CHANNEL=15551234567\n{env}")
        environ = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "WHATSAPP_"))}
        environ |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=environ, cwd=home,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return standin, port, home, log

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


def test_handshake_and_a_message_answered_once(world: World) -> None:
    standin, port, home, _log = world([{"text": "**Hello** ~~there~~"}, {"text": "second"}])
    _log_says(home, "whatsapp_cloud connected as Hermes Test")
    assert get(port, f"/whatsapp/webhook?hub.mode=subscribe&hub.verify_token={VERIFY}&hub.challenge=42") == (200, "42")
    assert get(port, "/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=nope&hub.challenge=42")[0] == 403
    first = StandIn.message("hi there", wamid="wamid.HI1")
    assert deliver(port, StandIn.payload(first), "wrong secret") == 401
    assert deliver(port, StandIn.payload(first), SECRET) == 200
    wait(standin.sent)
    assert deliver(port, StandIn.payload(first), SECRET) == 200   # Meta's retry after a lost answer
    assert deliver(port, StandIn.payload(StandIn.message("again", wamid="wamid.HI2")), SECRET) == 200
    wait(lambda: len(standin.sent()) >= 2)
    time.sleep(0.5)
    assert [m["text"]["body"] for m in standin.sent()] == ["*Hello* ~there~", "second"]
    reply = standin.sent()[0]
    assert reply["to"] == "15551234567" and reply["context"] == {"message_id": "wamid.HI1"}
    typing = [b for m, p, b in standin.calls if m == "POST" and b and b.get("status") == "read"]
    assert typing and typing[0]["typing_indicator"] == {"type": "text"}
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert "agent:main:whatsapp_cloud:dm:15551234567" in keys


def test_a_rate_limit_is_waited_out_and_buttons_are_native(world: World) -> None:
    standin, port, home, _log = world([{"text": "made it"}])
    _log_says(home, "whatsapp_cloud connected as")
    standin.fail(400, 130429, "Rate limit hit")
    assert deliver(port, StandIn.payload(StandIn.message("hello?")), SECRET) == 200
    wait(lambda: len(standin.sent()) >= 2)
    time.sleep(1.0)
    assert [m["text"]["body"] for m in standin.sent()] == ["made it", "made it"]
    assert deliver(port, StandIn.payload(StandIn.message("/new")), SECRET) == 200
    card = wait(lambda: [m for m in standin.sent() if m["type"] == "interactive"])[0]["interactive"]
    assert card["type"] == "button" and card["body"]["text"].startswith("⚠️ *Confirm /new*")
    labels = [b["reply"]["title"] for b in card["action"]["buttons"]]
    assert labels == ["✅ Approve Once", "🔒 Always Approve", "❌ Cancel"]
    tap = StandIn.message("", type="interactive", interactive={
        "type": "button_reply", "button_reply": card["action"]["buttons"][0]["reply"]})
    del tap["text"]
    assert deliver(port, StandIn.payload(tap), SECRET) == 200
    wait(lambda: [m for m in standin.sent() if m["type"] == "text"
                  and m["text"]["body"].startswith("✨ Session reset! Starting fresh.")])


def test_a_tapped_approval_is_answered_in_mains_words(world: World, tmp_path: Path) -> None:
    """`main`'s WhatsApp Cloud after a tap (`_handle_exec_approval_tap`): the command runs and the chat is told
    "✅ Approved." (a sent message cannot be edited)."""
    target = tmp_path / "work" / "victim"
    target.mkdir(parents=True)
    standin, port, home, _log = world([
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]}, {"text": "Removed."}])
    _log_says(home, "whatsapp_cloud connected as")
    assert deliver(port, StandIn.payload(StandIn.message("delete it")), SECRET) == 200
    card = wait(lambda: [m for m in standin.sent() if m["type"] == "interactive"], timeout=60)[0]["interactive"]
    assert [b["reply"]["title"] for b in card["action"]["buttons"]] == ["✅ Approve", "❌ Deny"]
    tap = StandIn.message("", type="interactive", interactive={
        "type": "button_reply", "button_reply": card["action"]["buttons"][0]["reply"]})
    del tap["text"]
    assert deliver(port, StandIn.payload(tap), SECRET) == 200
    for said in ("Removed.", "✅ Approved."):
        wait(lambda said=said: [m for m in standin.sent() if m["type"] == "text" and m["text"]["body"] == said],
             timeout=60)
    texts = [m["text"]["body"] for m in standin.sent() if m["type"] == "text"]
    assert texts.count("✅ Approved.") == 1
    assert not target.exists()


def test_media_in_by_id_and_out_by_upload(world: World, tmp_path: Path) -> None:
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    standin, port, home, _log = world([{"text": "a cat"}, {"text": f"Here:\nMEDIA:{chart}"}])
    _log_says(home, "whatsapp_cloud connected as")
    standin.blobs["991122"] = (b"\xff\xd8\xff\xe0jpeg", "image/jpeg")
    picture = StandIn.message("", type="image", image={"id": "991122", "mime_type": "image/jpeg", "caption": "what?"})
    del picture["text"]
    assert deliver(port, StandIn.payload(picture), SECRET) == 200
    wait(standin.sent)
    staged = list((home / "attachments").rglob("*.jpg"))
    assert len(staged) == 1 and staged[0].read_bytes() == b"\xff\xd8\xff\xe0jpeg"
    assert deliver(port, StandIn.payload(StandIn.message("draw one")), SECRET) == 200
    sent = wait(lambda: [m for m in standin.sent() if m["type"] == "image"])
    assert sent[0]["image"] == {"id": "MEDIA1"} or sent[0]["image"]["id"].startswith("MEDIA")
    assert standin.uploads and b"\x89PNG" in standin.uploads[0]["raw"]


def test_a_rejected_token_keeps_the_platform_down(world: World) -> None:
    _standin, port, home, _log = world([], token="EAAG-revoked")
    text = _log_says(home, "whatsapp_cloud stays down")
    assert "WhatsApp Cloud access token rejected (graph error 190 (HTTP 401): Invalid OAuth access token.)" in text
    assert get(port, "/health")[0] == 0


def test_voice_conversion_preserves_the_source_and_existing_ogg(tmp_path: Path) -> None:
    from hermes.gateway import MediaKind, OutFile
    from hermes.gateway.platforms.whatsapp_cloud import _upload

    original, sibling = tmp_path / "music.mp3", tmp_path / "music.ogg"
    original.write_bytes(b"mp3")
    sibling.write_bytes(b"existing recording")
    ffmpeg = tmp_path / "ffmpeg"
    trace = tmp_path / "target"
    ffmpeg.write_text("""#!/usr/bin/env python3
import sys
from pathlib import Path
target = Path(sys.argv[-1])
Path(__file__).with_name("target").write_text(str(target))
target.write_bytes(b"converted")
raise SystemExit(0 if Path(sys.argv[sys.argv.index("-i") + 1]).read_bytes() == b"mp3" else 1)
""")
    ffmpeg.chmod(0o700)
    voice = OutFile(str(original), MediaKind.VOICE)
    assert _upload(voice, str(ffmpeg)) == ("music.ogg", b"converted", "audio/ogg; codecs=opus")
    first = Path(trace.read_text())
    assert not first.parent.exists() and sibling.read_bytes() == b"existing recording"
    assert original.read_bytes() == b"mp3"
    assert _upload(OutFile(str(original), MediaKind.AUDIO), str(ffmpeg)) == ("music.mp3", b"mp3", "audio/mpeg")
    assert Path(trace.read_text()) == first
    original.write_bytes(b"fallback")
    assert _upload(voice, str(ffmpeg)) == ("music.mp3", b"fallback", "audio/mpeg")
    second = Path(trace.read_text())
    assert second != first and not second.parent.exists()
    assert _upload(voice, str(tmp_path / "missing")) == ("music.mp3", b"fallback", "audio/mpeg")
    assert sibling.read_bytes() == b"existing recording"
