"""LINE through the real gateway process against a local Messaging API (`line_standin.py`), with the
test posting signed webhooks as LINE does.

What a LINE user sees: a message is answered once on its free reply token, in plain text (Markdown
gone, a link as `label (url)`), with the loading animation while the agent works, even when LINE
delivers the webhook again; a post not signed with the channel secret, and a sender outside LINE's
allowlists, never reach the agent; when the reply token is gone the answer is pushed, and a push
refused for a burst (429) is waited out and arrives once; an answer slower than the threshold
leaves a "Get answer" button on the reply token and arrives when tapped; a picture reaches the model
and a picture the model names is offered to LINE at the public URL, which serves it; a rejected
token keeps LINE down and says why.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from line_standin import SECRET, TOKEN, StandIn
from platform_world import World, free_port, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _start(world: World, standin: StandIn, steps: list[dict[str, object]], *, token: str = TOKEN,
           env: dict[str, str] | None = None) -> tuple[Path, Path, int]:
    world.closers.append(standin.close)
    port = free_port()
    variables = {"LINE_CHANNEL_ACCESS_TOKEN": token, "LINE_CHANNEL_SECRET": SECRET, "LINE_HOST": "127.0.0.1",
                 "LINE_PORT": str(port), "LINE_ALLOWED_USERS": "Ualice", "LINE_ALLOWED_GROUPS": "Cteam", **(env or {})}
    block = (f"platforms:\n  line:\n    api_base_url: {standin.url}\n    data_base_url: {standin.url}\n"
             "    home_channel:\n      chat_id: Ualice\n")
    home, log = world.gateway(steps, config=block, env=variables, strip=("LINE_",))
    return home, log, port


def test_a_message_is_answered_once_on_its_reply_token(world: World) -> None:
    standin = StandIn()
    home, log, port = _start(world, standin, [{"text": "**Done.** See [the doc](https://x.io/a)\n- one"}])
    log_says(home, "line connected as")
    event = standin.message("remind me at 5")
    assert standin.deliver(port, [event]) == 200
    standin.wait(standin.sent)
    assert standin.deliver(port, [event | {"deliveryContext": {"isRedelivery": True}}]) == 200
    time.sleep(1.0)
    assert standin.sent() == [("reply", {"type": "text", "text": "Done. See the doc (https://x.io/a)\n• one"})]
    assert user_texts(log) == ["remind me at 5"]
    assert standin.called("/v2/bot/chat/loading/start")[0] == {"chatId": "Ualice", "loadingSeconds": 60}


def test_unsigned_posts_and_strangers_never_reach_the_agent(world: World) -> None:
    standin = StandIn()
    home, log, port = _start(world, standin, [{"text": "hi team"}])
    log_says(home, "line connected as")
    assert standin.deliver(port, [standin.message("let me in")], secret="guess") == 401
    assert standin.deliver(port, [standin.message("me too", message_id="m2", user="Ustranger")]) == 200
    group = {"type": "group", "groupId": "Cteam", "userId": "Ualice"}
    assert standin.deliver(port, [standin.message("hello group", message_id="m3", source=group)]) == 200
    standin.wait(standin.sent)
    time.sleep(0.5)
    assert user_texts(log) == ["hello group"]
    assert standin.sent() == [("reply", {"type": "text", "text": "hi team"})]


def test_without_a_reply_token_the_answer_is_pushed_after_a_burst_refusal(world: World) -> None:
    standin = StandIn()
    home, _log, port = _start(world, standin, [{"text": "pushed"}])
    log_says(home, "line connected as")
    event = standin.message("hello")
    standin.tokens.discard(event["replyToken"])   # LINE no longer takes it
    standin.refuse_push(429, retry_after="1")
    assert standin.deliver(port, [event]) == 200
    standin.wait(standin.sent)
    time.sleep(1.0)
    assert standin.sent() == [("push", {"type": "text", "text": "pushed"})]
    assert len(standin.called("/v2/bot/message/push")) == 2


def test_a_slow_answer_waits_behind_a_button(world: World) -> None:
    standin = StandIn()
    home, _log, port = _start(world, standin, [{"text": "the **slow** answer", "delay": 4}],
                              env={"LINE_SLOW_RESPONSE_THRESHOLD": "1"})
    log_says(home, "line connected as")
    standin.deliver(port, [standin.message("think hard")])
    button = standin.wait(lambda: standin.sent("template"))[0][1]
    assert button["template"]["actions"][0]["label"] == "Get answer"
    data = button["template"]["actions"][0]["data"]
    standin.deliver(port, [standin.tap(data)])
    early = standin.wait(lambda: [m for _, m in standin.sent("text")])
    assert early == [{"type": "text", "text": "🤔 Still thinking. Tap below to fetch the answer when it's ready."}]
    time.sleep(5)   # the answer comes meanwhile, and is held
    assert [m for _, m in standin.sent("text")] == early   # held, not pushed
    standin.deliver(port, [standin.tap(data)])
    standin.wait(lambda: len(standin.sent("text")) == 2)
    assert standin.sent("text")[1] == ("reply", {"type": "text", "text": "the slow answer"})
    standin.deliver(port, [standin.tap(data)])
    standin.wait(lambda: len(standin.sent("text")) == 3)
    assert standin.sent("text")[2][1]["text"] == "Already replied ✅"
    standin.deliver(port, [standin.tap(json.dumps({"action": "show_response", "request_id": "nope"}))])
    standin.wait(lambda: len(standin.sent("text")) == 4)
    assert standin.sent("text")[3][1]["text"] == "That request has expired — send your message again."


def test_a_picture_in_and_a_picture_out(world: World, tmp_path: Path) -> None:
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    standin = StandIn()
    standin.blobs["img1"] = b"\xff\xd8\xff\xe0jpeg"
    home, log, port = _start(world, standin, [{"text": "a cat"}, {"text": f"Here:\nMEDIA:{chart}"}],
                             env={"LINE_PUBLIC_URL": "https://line.example.com"})
    log_says(home, "line connected as")
    standin.deliver(port, [standin.message("", message_id="img1", type="image")])
    standin.wait(standin.sent)
    staged = list((home / "attachments").rglob("*.jpg"))
    assert len(staged) == 1 and staged[0].read_bytes() == b"\xff\xd8\xff\xe0jpeg"
    # the picture reaches the agent's image path (described for a model without vision, as `main` does),
    # and the adapter's own placeholder text follows
    first = user_texts(log)[0]
    assert first.startswith("[The user sent an image") and first.endswith("[image]"), first
    standin.deliver(port, [standin.message("draw one", message_id="m9")])
    image = standin.wait(lambda: standin.sent("image"))[0][1]
    url = image["originalContentUrl"]
    assert url.startswith("https://line.example.com/line/media/") and url.endswith("/chart.png")
    local = url.replace("https://line.example.com", f"http://127.0.0.1:{port}")
    with urllib.request.urlopen(local, timeout=10) as reply:
        assert reply.read() == b"\x89PNG\r\n\x1a\nfake"


def test_a_rejected_token_keeps_line_down(world: World) -> None:
    standin = StandIn()
    home, _log, _port = _start(world, standin, [], token="revoked")
    content = log_says(home, "line stays down")
    assert "LINE channel access token rejected (401)" in content
