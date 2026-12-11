"""BlueBubbles (iMessage) through the real gateway process against a local BlueBubbles server
(`bluebubbles_standin.py`), which posts to the webhook the gateway registers with it.

What an iMessage user sees: a text is answered once, as plain text (Markdown gone, a link's URL on
its own line), even when BlueBubbles posts the message again as an `updated-message`; the chat is
marked read and shows typing; a post without the server password never reaches the agent; in a
group with `require_mention` only a message naming the wake word is answered, without the wake
word; a burst refusal (429) is waited out and the reply arrives once; a picture reaches the model
and a voice note the model names arrives as an iMessage audio message; a password the server
rejects keeps BlueBubbles down and says why.
"""
from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from bluebubbles_standin import StandIn
from platform_world import World, free_port, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")
ALICE, DM, GROUP = "+15550001111", "iMessage;-;+15550001111", "iMessage;+;chat777"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _start(world: World, standin: StandIn, steps: list[dict[str, object]], *, password: str | None = None,
           env: dict[str, str] | None = None) -> tuple[Path, Path]:
    world.closers.append(standin.close)
    variables = {"BLUEBUBBLES_SERVER_URL": standin.url, "BLUEBUBBLES_PASSWORD": password or standin.password,
                 "BLUEBUBBLES_WEBHOOK_PORT": str(free_port()), "BLUEBUBBLES_ALLOWED_USERS": ALICE, **(env or {})}
    block = f"platforms:\n  bluebubbles:\n    home_channel:\n      chat_id: '{DM}'\n"
    return world.gateway(steps, config=block, env=variables, strip=("BLUEBUBBLES_",))


def test_a_text_is_answered_once_in_plain_text(world: World) -> None:
    standin = StandIn()
    home, log = _start(world, standin, [{"text": "**Done.** See [the doc](https://x.io/a)"}])
    log_says(home, "bluebubbles connected as")
    hook = standin.wait(lambda: list(standin.hooks.values()))[0]
    assert hook["events"] == ["new-message", "updated-message"] and "password=s3cret%20pass" in hook["url"]
    assert standin.deliver(StandIn.message("remind me at 5")) == 200
    sent = standin.wait(standin.sent)
    assert standin.deliver(StandIn.message("remind me at 5"), event="updated-message") == 200
    time.sleep(1.0)
    assert [(m["chatGuid"], m["message"]) for m in standin.sent()] == [(DM, "Done. See the doc\nhttps://x.io/a")]
    assert sent[0]["selectedMessageGuid"] == "msg-in-1" and sent[0]["method"] == "private-api"
    assert user_texts(log) == ["remind me at 5"]
    assert standin.called("POST", f"/api/v1/chat/{DM}/read") and standin.called("POST", f"/api/v1/chat/{DM}/typing")


def test_a_post_without_the_password_is_refused(world: World) -> None:
    standin = StandIn()
    home, log = _start(world, standin, [{"text": "only once"}])
    log_says(home, "bluebubbles connected as")
    standin.wait(lambda: standin.hooks)
    assert standin.deliver(StandIn.message("let me in"), password="guess") == 401
    assert standin.deliver(StandIn.message("let me in"), password="") == 401
    assert standin.deliver(StandIn.message("it is me", guid="msg-2")) == 200
    standin.wait(standin.sent)
    time.sleep(0.5)
    assert user_texts(log) == ["it is me"]


def test_groups_need_the_wake_word_and_a_burst_refusal_is_waited_out(world: World) -> None:
    standin = StandIn()
    home, log = _start(world, standin, [{"text": "hello group"}], env={"BLUEBUBBLES_REQUIRE_MENTION": "true"})
    log_says(home, "bluebubbles connected as")
    standin.wait(lambda: standin.hooks)
    standin.refuse(429, retry_after="1")
    assert standin.deliver(StandIn.message("just chatting", guid="g1", chat=GROUP, isGroup=True)) == 200
    assert standin.deliver(StandIn.message("Hermes, what's up?", guid="g2", chat=GROUP, isGroup=True)) == 200
    standin.wait(standin.sent)
    time.sleep(1.5)
    sent = [(m["chatGuid"], m["message"]) for m in standin.sent()]
    assert sent == [(GROUP, "hello group")] * 2   # refused once, then sent
    assert user_texts(log) == ["what's up?"]


def test_a_picture_in_and_a_voice_note_out(world: World, tmp_path: Path) -> None:
    memo = tmp_path / "reply.ogg"
    memo.write_bytes(b"OggS fake opus")
    standin = StandIn()
    standin.blobs["att-1"] = b"\xff\xd8\xff\xe0jpeg"
    home, _log = _start(world, standin, [{"text": "a cat"}, {"text": f"[[audio_as_voice]]\nMEDIA:{memo}"}])
    log_says(home, "bluebubbles connected as")
    standin.wait(lambda: standin.hooks)
    standin.deliver(StandIn.message("", attachments=[{"guid": "att-1", "mimeType": "image/jpeg",
                                                      "transferName": "IMG_1.jpg", "totalBytes": 8}]))
    standin.wait(standin.sent)
    staged = list((home / "attachments").rglob("*.jpg"))
    assert len(staged) == 1 and staged[0].read_bytes() == b"\xff\xd8\xff\xe0jpeg"
    standin.deliver(StandIn.message("say it", guid="msg-3"))
    upload = standin.wait(lambda: standin.sent("/api/v1/message/attachment"))[0]
    assert b'name="chatGuid"\r\n\r\n' + DM.encode() in upload and b"OggS fake opus" in upload
    assert b'name="isAudioMessage"\r\n\r\ntrue' in upload


def test_a_rejected_password_keeps_bluebubbles_down(world: World) -> None:
    standin = StandIn()
    home, _log = _start(world, standin, [], password="wrong")
    content = log_says(home, "bluebubbles stays down")
    assert "rejected the password (401). Check BLUEBUBBLES_PASSWORD." in content
    assert not standin.hooks
