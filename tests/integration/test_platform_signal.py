"""Signal through the real gateway process against a local signal-cli daemon (`signal_standin.py`).

What a Signal user sees: a DM is answered once, with Signal's own styles (no Markdown characters),
sent to the contact's service id; the same envelope streamed again after the stream dropped is not
answered twice; in groups the bot answers only in allowed groups and, with `require_mention`, only
when @mentioned (its own mention taken out of what the model reads); a Note to Self is answered and
the echo of the bot's own reply is not taken for a message; Signal's rate limit is waited out and the
reply still arrives once; a picture reaches the model and a file the model names reaches the chat;
an account the daemon does not serve keeps Signal down and says why.
"""
from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import World, log_says, user_texts
from signal_standin import StandIn

pytestmark = pytest.mark.platforms("posix")
ACCOUNT = "+15559990000"
ALICE, ALICE_UUID = "+15550001111", "8f7e6d5c-0000-4000-8000-000000000001"
GROUP = "grp/A+b9z=="


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _start(world: World, standin: StandIn, steps: list[dict[str, object]], *, config: str = "",
           env: dict[str, str] | None = None) -> tuple[Path, Path]:
    world.closers.append(standin.close)
    variables = {"SIGNAL_HTTP_URL": standin.url, "SIGNAL_ACCOUNT": ACCOUNT,
                 "SIGNAL_ALLOWED_USERS": f"{ALICE},{ACCOUNT}", **(env or {})}
    block = f"platforms:\n  signal:\n    home_channel:\n      chat_id: '{ALICE}'\n{config}"
    home, log = world.gateway(steps, config=block, env=variables, strip=("SIGNAL_",))
    log_says(home, "signal connected as")
    standin.wait(standin.listening)
    return home, log


def test_a_dm_is_answered_once_with_signal_styles(world: World) -> None:
    standin = StandIn(ACCOUNT)
    home, log = _start(world, standin, [{"text": "**Done.** See `notes.md`"}, {"text": "second"}])
    standin.push(StandIn.dm("remind me at 5"))
    sent = standin.wait(standin.sent)
    assert (sent[0]["recipient"], sent[0]["message"], sent[0]["textStyles"]) == (
        [ALICE_UUID], "Done. See notes.md", ["0:5:BOLD", "10:8:MONOSPACE"])
    assert "sendTyping" in standin.methods()
    standin.drop_streams()
    standin.wait(standin.listening, timeout=40)
    standin.push(StandIn.dm("remind me at 5"))   # streamed again: the same message
    standin.push(StandIn.dm("and at 6", ts=1_760_000_005_000))
    standin.wait(lambda: len(standin.sent()) >= 2)
    time.sleep(1.0)
    assert [m["message"] for m in standin.sent()] == ["Done. See notes.md", "second"]
    assert user_texts(log) == ["remind me at 5", "and at 6"]
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert f"agent:main:signal:dm:{ALICE}" in keys


def test_groups_are_allowed_by_id_and_gated_by_mention(world: World) -> None:
    standin = StandIn(ACCOUNT)
    _home, log = _start(world, standin, [{"text": "hi all"}], config="    require_mention: true\n",
                        env={"SIGNAL_GROUP_ALLOWED_USERS": GROUP})
    standin.push(StandIn.dm("elsewhere ￼", ts=1, groupInfo={"groupId": "other=="},
                            mentions=[{"start": 10, "length": 1, "number": ACCOUNT}]))
    standin.push(StandIn.dm("just chatting", ts=2, groupInfo={"groupId": GROUP, "groupName": "Team"}))
    standin.push(StandIn.dm("😀 ￼ what's up?", ts=3, groupInfo={"groupId": GROUP, "groupName": "Team"},
                            mentions=[{"start": 3, "length": 1, "number": ACCOUNT, "uuid": "bot-uuid"}]))
    sent = standin.wait(standin.sent)
    time.sleep(1.0)
    assert [(m.get("groupId"), m["message"]) for m in standin.sent()] == [(GROUP, "hi all")]
    assert user_texts(log) == ["😀 what's up?"]   # the mention counted in UTF-16 units, as Signal counts it
    assert "recipient" not in sent[0]


def test_note_to_self_is_answered_and_the_echo_is_not(world: World) -> None:
    standin = StandIn(ACCOUNT, echo=True)
    _home, log = _start(world, standin, [{"text": "noted"}, {"text": "would loop"}])
    standin.push({"sourceNumber": ACCOUNT, "sourceUuid": "self-uuid", "timestamp": 1_760_000_000_000,
                  "syncMessage": {"sentMessage": {"destinationNumber": ACCOUNT, "timestamp": 1_760_000_000_000,
                                                  "message": "buy milk"}}})
    standin.push({"sourceNumber": ACCOUNT, "timestamp": 5, "syncMessage": {"readMessages": [{"timestamp": 1}]}})
    standin.wait(standin.sent)
    time.sleep(1.5)
    assert [m["message"] for m in standin.sent()] == ["noted"]
    assert user_texts(log) == ["buy milk"]


def test_a_rate_limit_is_waited_out(world: World) -> None:
    standin = StandIn(ACCOUNT)
    _start(world, standin, [{"text": "after the wait"}])
    standin.refuse({"code": -5, "message": "Failed to send message due to rate limiting",
                    "data": {"response": {"timestamp": 0, "results": [
                        {"type": "RATE_LIMIT_FAILURE", "retryAfterSeconds": 1}]}}})
    standin.push(StandIn.dm("hello"))
    standin.wait(standin.sent)
    time.sleep(1.0)
    assert [m["message"] for m in standin.sent()] == ["after the wait"]
    assert standin.methods().count("send") == 2


def test_a_picture_in_and_a_file_out(world: World, tmp_path: Path) -> None:
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    standin = StandIn(ACCOUNT)
    standin.blobs["att1"] = b"\xff\xd8\xff\xe0jpeg"
    home, _log = _start(world, standin, [{"text": "a cat"}, {"text": f"Here:\nMEDIA:{chart}"}])
    standin.push(StandIn.dm("what is this?", attachments=[
        {"id": "att1", "contentType": "image/jpeg", "filename": None, "size": 8}]))
    standin.wait(standin.sent)
    staged = list((home / "attachments").rglob("*.jpg"))
    assert len(staged) == 1 and staged[0].read_bytes() == b"\xff\xd8\xff\xe0jpeg"
    standin.push(StandIn.dm("draw one", ts=1_760_000_009_000))
    files = standin.wait(lambda: [m for m in standin.sent() if m.get("attachments")])
    assert files[0]["attachments"] == [str(chart)] and files[0]["recipient"] == [ALICE_UUID]


def test_an_account_the_daemon_does_not_serve_keeps_signal_down(world: World) -> None:
    standin = StandIn(ACCOUNT, accounts=["+15557771234"])
    world.closers.append(standin.close)
    home, _log = world.gateway([], config="", env={"SIGNAL_HTTP_URL": standin.url, "SIGNAL_ACCOUNT": ACCOUNT,
                                                   "SIGNAL_ALLOWED_USERS": ALICE}, strip=("SIGNAL_",))
    content = log_says(home, "signal stays down")
    assert "Signal account +155****0000 is not registered with the signal-cli daemon" in content
    assert "(it serves +155****1234). Check SIGNAL_ACCOUNT." in content
    assert standin.listening() == 0
