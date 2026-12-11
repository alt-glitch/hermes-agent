"""ntfy through the real gateway process against a local ntfy server (`ntfy_standin.py`).

What an ntfy user sees: a message published to the subscribed topic is answered once on the publish
topic, and the agent's own publishes (tagged `hermes-agent`) are never taken for the user's, even
when they come back on the same topic; after the server drops the stream the gateway subscribes
again and the next message is answered; a token the server rejects keeps ntfy down and says why.
"""
from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from ntfy_standin import StandIn
from platform_world import World, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _start(world: World, standin: StandIn, steps: list[dict[str, object]], *, publish: str = "",
           token: str = "tk") -> tuple[Path, Path]:
    env = {"NTFY_TOPIC": "hermes-in", "NTFY_SERVER_URL": standin.url, "NTFY_TOKEN": token,
           "NTFY_ALLOWED_USERS": "hermes-in", "NTFY_HOME_CHANNEL": "hermes-in"}
    if publish:
        env["NTFY_PUBLISH_TOPIC"] = publish
    return world.gateway(steps, config="", env=env, strip=("NTFY_",))


def test_a_message_is_answered_on_the_publish_topic(world: World) -> None:
    standin = StandIn(token="tk")
    world.closers.append(standin.close)
    home, log = _start(world, standin, [{"text": "**pong**"}, {"text": "again"}], publish="hermes-out")
    log_says(home, "ntfy connected as")
    standin.wait(lambda: standin.subscribed())
    standin.publish("hermes-in", "ping", event_id="e1")
    standin.wait(lambda: standin.sent())
    reply = standin.sent()[0]
    assert (reply["topic"], reply["message"], reply["tags"], reply["markdown"]) == (
        "hermes-out", "**pong**", ["hermes-agent"], None)
    standin.drop_subscribers()
    standin.wait(lambda: standin.subscribed(), timeout=40)
    standin.publish("hermes-in", "ping", event_id="e1")   # the same event again: answered once
    standin.publish("hermes-in", "still there?", event_id="e2")
    standin.wait(lambda: len(standin.sent()) >= 2)
    time.sleep(1.0)
    assert [m["message"] for m in standin.sent()] == ["**pong**", "again"]
    assert user_texts(log) == ["ping", "still there?"]


def test_its_own_publishes_are_not_messages(world: World) -> None:
    standin = StandIn(token="tk")
    world.closers.append(standin.close)
    home, log = _start(world, standin, [{"text": "one answer"}, {"text": "would loop"}])
    log_says(home, "ntfy connected as")
    standin.wait(lambda: standin.subscribed())
    standin.publish("hermes-in", "hello")
    standin.wait(lambda: standin.sent())
    time.sleep(1.5)   # our reply came back on the same topic, tagged
    assert [m["message"] for m in standin.sent()] == ["one answer"]
    assert user_texts(log) == ["hello"]


def test_a_rejected_token_keeps_ntfy_down(world: World) -> None:
    standin = StandIn(token="tk")
    world.closers.append(standin.close)
    home, _log = _start(world, standin, [], token="wrong")
    content = log_says(home, "ntfy stays down")
    assert "ntfy server rejected auth (401). Check NTFY_TOKEN." in content
