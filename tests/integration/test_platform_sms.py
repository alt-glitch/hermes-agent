"""SMS (Twilio) through the real gateway process: a local Twilio stand-in (`twilio_standin.py`) takes
the replies, and the test posts signed webhooks the way Twilio does.

What an SMS user sees: a text is answered once from the configured number, as plain text (Markdown
stripped), even when Twilio posts the same message again; a post that is not signed by Twilio is
refused and never reaches the agent; a reply Twilio refuses for a burst (429) still arrives once,
after the wait; without the public webhook URL the platform refuses to start and says why.
"""
from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import World, free_port, log_says, user_texts
from twilio_standin import StandIn, text

pytestmark = pytest.mark.platforms("posix")
NUMBER = "+15559990000"
PUBLIC = "https://sms.example.com/webhooks/twilio"   # what the Twilio console posts to, and signs


@pytest.fixture
def world(tmp_path: Path) -> Iterator[tuple[World, StandIn]]:
    world, standin = World(tmp_path), StandIn()
    world.closers.append(standin.close)
    yield world, standin
    world.close()


def _start(world: World, standin: StandIn, steps: list[dict[str, object]], *,
           url: bool = True) -> tuple[Path, Path, str]:
    port = free_port()
    webhook = f"http://127.0.0.1:{port}/webhooks/twilio"
    env = {"TWILIO_ACCOUNT_SID": standin.account, "TWILIO_AUTH_TOKEN": standin.token, "TWILIO_PHONE_NUMBER": NUMBER,
           "SMS_WEBHOOK_PORT": str(port), "SMS_ALLOWED_USERS": "+15550001111", "SMS_HOME_CHANNEL": "+15550001111"}
    if url:
        env["SMS_WEBHOOK_URL"] = PUBLIC
    home, log = world.gateway(steps, config=f"platforms:\n  sms:\n    extra:\n      base_url: {standin.url}\n",
                              env=env, strip=("TWILIO_", "SMS_"))
    return home, log, webhook


def test_a_text_is_answered_once_in_plain_text(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, log, webhook = _start(gateway, standin, [{"text": "**Done.** See `notes.md` and [the doc](https://x.io)"}])
    log_says(home, "sms connected as")
    log_says(home, "Twilio webhook listening")
    assert text(webhook, standin.token, "remind me at 5", sid="SMabc", signed_url=PUBLIC) == 200
    standin.wait(lambda: standin.sent())
    assert text(webhook, standin.token, "remind me at 5", sid="SMabc", signed_url=PUBLIC) == 200   # a retry
    time.sleep(1.0)
    sent = standin.sent()
    assert [(m["From"], m["To"], m["Body"]) for m in sent] == [
        (NUMBER, "+15550001111", "Done. See notes.md and the doc")]
    assert user_texts(log) == ["remind me at 5"]


def test_an_unsigned_post_is_refused(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, log, webhook = _start(gateway, standin, [{"text": "never"}])
    log_says(home, "Twilio webhook listening")
    assert text(webhook, standin.token, "let me in", sign=False) == 403
    assert text(webhook, "wrong-token", "let me in", signed_url=PUBLIC) == 403
    assert text(webhook, standin.token, "signed for the local URL") == 403
    with_port = PUBLIC.replace("sms.example.com", "sms.example.com:443")
    assert text(webhook, standin.token, "signed with the port", signed_url=with_port) == 200
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not user_texts(log):
        time.sleep(0.1)
    assert user_texts(log) == ["signed with the port"], (home / "logs" / "gateway.log").read_text()
    content = (home / "logs" / "gateway.log").read_text()
    assert "missing X-Twilio-Signature header" in content and "invalid Twilio signature" in content


def test_a_burst_refusal_is_waited_out(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, _log, webhook = _start(gateway, standin, [{"text": "after the wait"}])
    log_says(home, "Twilio webhook listening")
    standin.refuse(429, 20429, "Too Many Requests", retry_after="1")
    assert text(webhook, standin.token, "hello", signed_url=PUBLIC) == 200
    standin.wait(lambda: standin.sent())
    time.sleep(1.0)
    assert [m["Body"] for m in standin.sent()] == ["after the wait"]
    assert len(standin.posts) == 2


def test_without_the_webhook_url_sms_stays_down(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, _log, _webhook = _start(gateway, standin, [], url=False)
    content = log_says(home, "SMS (Twilio) stays down")
    assert "SMS_WEBHOOK_URL is required for Twilio signature validation" in content
    assert "Twilio webhook listening" not in content
