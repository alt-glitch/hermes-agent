"""Google Chat through the real gateway process, against a local stand-in for Google's OAuth, Cloud Pub/Sub
and Chat APIs (`google_chat_standin.py`); this test publishes Chat events the way Chat does, and
`tests/e2e/fake_provider.py` is the model.

What a Google Chat user sees: a DM is answered once, in Chat's markup, in the "Hermes is thinking…"
message the bot posted while it worked, also when Chat delivers the same message again; a group space's
answer lands in the message's thread, and another bot's message is ignored; in a DM a reply in a
thread (also one counted by `main` before the move) is its own conversation answered in that thread; a
throttled reply is waited out and arrives once; a rejected service-account key or a missing
subscription keeps Google Chat down and says why; files sent by a user reach the agent, and files out
go up as the user whose OAuth token `main`'s `/setup-files` stored, or the chat is told how to enable
them.
"""

import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("google.auth", reason="the google-chat extra is not installed")
sys.path.insert(0, str(Path(__file__).parent))
from google_chat_standin import BOT_TOKEN, SUBSCRIPTION, StandIn, chat_event
from platform_world import World, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")
THINKING = "Hermes is thinking…"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[tuple[World, StandIn]]:
    world, standin = World(tmp_path), StandIn()
    world.closers.append(standin.close)
    yield world, standin
    world.close()


def _start(world: World, standin: StandIn, steps: list[dict[str, Any]], *, account: dict[str, Any] | None = None,
           extra: str = "", before: dict[str, Any] | None = None) -> tuple[Path, Path]:
    """Start the gateway; *before* are files `main` left in the home, written while the stand-in holds
    the gateway's first token request (it reads them after that)."""
    key = world.root / "sa.json"
    key.write_text(json.dumps(account or standin.service_account()))
    env = {"GOOGLE_CHAT_SUBSCRIPTION_NAME": SUBSCRIPTION, "GOOGLE_CHAT_PROJECT_ID": "hermes-test",
           "GOOGLE_CHAT_SERVICE_ACCOUNT_JSON": str(key), "GOOGLE_CHAT_ALLOWED_USERS": "ada@example.com,bob@example.com"}
    config = (f"platforms:\n  google_chat:\n    home_channel: 'spaces/DM1'\n{extra}    extra:\n"
              f"      chat_url: {standin.url}\n      pubsub_url: {standin.pubsub_url}\n"
              f"      token_url: {standin.url}/token\n")
    standin.gate.clear()
    home, log = world.gateway(steps, config=config, env=env, strip=("GOOGLE_",))
    for name, value in (before or {}).items():
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text(json.dumps(value))
    standin.gate.set()
    return home, log


def _keys(home: Path) -> set[str]:
    return set(json.loads((home / "sessions" / "sessions.json").read_text()))


def test_a_dm_is_answered_once_in_chat_markup(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, log = _start(gateway, standin, [{"text": "**Done.** See `notes.md` and [the doc](https://x.io)",
                                           "delay": 1.0}])
    log_says(home, "google_chat connected as")
    event = chat_event("remind me at 5", name="spaces/DM1/messages/m-ada-1")
    first = standin.publish(event)
    [marker] = standin.wait(lambda: [m for m in standin.posted() if m.edits])
    again = standin.publish(event)   # Chat delivers the same message twice
    standin.wait(lambda: again in standin.acked)
    time.sleep(1.0)
    assert [m.body["text"] for m in standin.posted()] == [THINKING]
    assert marker.edits == ["*Done.* See `notes.md` and <https://x.io|the doc>"]
    assert marker.reply_option is None and marker.token == BOT_TOKEN   # the DM's main flow: top-level
    assert standin.acked == [first, again]
    assert user_texts(log) == ["remind me at 5"]
    assert "agent:main:google_chat:dm:spaces/DM1" in _keys(home)


def test_a_group_thread_is_answered_in_its_thread(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, log = _start(gateway, standin, [{"text": "on it", "delay": 1.0}])
    log_says(home, "google_chat connected as")
    thread = "spaces/TEAM/threads/T1"
    standin.publish(chat_event("hi other bot", space="spaces/TEAM", space_type="SPACE", thread=thread,
                               user="users/999", sender_type="BOT"))
    standin.publish(chat_event("check the deploy", space="spaces/TEAM", space_type="SPACE", thread=thread))
    [answer] = standin.wait(lambda: [m for m in standin.posted() if m.edits])
    assert answer.space == "spaces/TEAM" and answer.thread == thread
    assert answer.reply_option == "REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD" and answer.edits == ["on it"]
    assert user_texts(log) == ["[Ada] check the deploy"]   # a thread is shared: the gateway names the speaker
    assert f"agent:main:google_chat:group:spaces/TEAM:{thread}" in _keys(home)


def test_a_dm_thread_is_its_own_conversation(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    old = "spaces/DM1/threads/OLD"
    home, log = _start(gateway, standin, [{"text": "top", "delay": 0.5}, {"text": "side", "delay": 0.5},
                                          {"text": "older", "delay": 0.5}],
                       before={"google_chat_thread_counts.json": {"spaces/DM1": {old: 3}}})
    log_says(home, "google_chat connected as")
    standin.publish(chat_event("first"))
    [top] = standin.wait(lambda: [m for m in standin.posted() if m.edits == ["top"]])
    standin.publish(chat_event("under your answer", thread=top.thread))   # "reply in thread" on the bot's answer
    [side] = standin.wait(lambda: [m for m in standin.posted() if m.edits == ["side"]])
    assert side.thread == top.thread and side.reply_option == "REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD"
    standin.publish(chat_event("in a thread main counted", thread=old))
    [older] = standin.wait(lambda: [m for m in standin.posted() if m.edits == ["older"]])
    assert older.thread == old
    assert user_texts(log) == ["first", "under your answer", "in a thread main counted"]
    assert {"agent:main:google_chat:dm:spaces/DM1", f"agent:main:google_chat:dm:spaces/DM1:{top.thread}",
            f"agent:main:google_chat:dm:spaces/DM1:{old}"} <= _keys(home)
    counts = json.loads((home / "google_chat_thread_counts.json").read_text())
    assert counts["spaces/DM1"][old] == 5 and counts["spaces/DM1"][top.thread] >= 2


def test_a_throttled_reply_is_waited_out(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, _log = _start(gateway, standin, [{"text": "after the wait"}], extra="    typing_indicator: false\n")
    log_says(home, "google_chat connected as")
    standin.refuse(429, "Quota exceeded for quota metric 'Write requests per minute per space'")
    standin.publish(chat_event("hello"))
    standin.wait(standin.posted)
    time.sleep(1.5)
    assert [m.body["text"] for m in standin.posted()] == ["after the wait"]
    assert standin.creates == 2


def test_a_rejected_key_keeps_google_chat_down(world: tuple[World, StandIn]) -> None:
    from cryptography.hazmat.primitives.asymmetric import rsa

    gateway, standin = world
    stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    home, _log = _start(gateway, standin, [], account=standin.service_account(key=stranger))
    text = log_says(home, "google_chat stays down")
    assert "Google rejected the Google Chat credentials (Invalid JWT Signature.)" in text
    assert "google_chat connected as" not in text


def test_a_missing_subscription_keeps_google_chat_down(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    standin.subscription_status = 404
    home, _log = _start(gateway, standin, [])
    assert "Pub/Sub subscription not found at configured path" in log_says(home, "google_chat stays down")


def test_files_in_and_out(world: tuple[World, StandIn], tmp_path: Path) -> None:
    gateway, standin = world
    report = tmp_path / "report.pdf"
    report.write_bytes(b"%PDF-1.4 fake")
    standin.users["refresh-ada"] = "ya29.ada"
    expired = {"token": "ya29.stale", "refresh_token": "refresh-ada", "token_uri": f"{standin.url}/token",
               "client_id": "cid", "client_secret": "csecret", "expiry": "2020-01-01T00:00:00.000000Z",
               "type": "authorized_user"}
    home, _log = _start(gateway, standin, [{"text": "noted", "delay": 0.5}, {"text": f"Here:\nMEDIA:{report}"},
                                           {"text": f"Again:\nMEDIA:{report}"}],
                        before={"google_chat_user_tokens/ada@example.com.json": expired})
    log_says(home, "google_chat connected as")
    standin.media["spaces/DM1/messages/x/attachments/a"] = b"hello file"
    standin.publish(chat_event("read this", attachment=[{
        "name": "spaces/DM1/messages/x/attachments/a", "contentName": "notes.txt", "contentType": "text/plain",
        "attachmentDataRef": {"resourceName": "spaces/DM1/messages/x/attachments/a"}, "source": "UPLOADED_CONTENT"}]))
    standin.wait(lambda: [m for m in standin.posted() if m.edits == ["noted"]])
    staged = [p for p in (home / "cache" / "documents").glob("doc_*_notes.txt")]
    assert [p.read_bytes() for p in staged] == [b"hello file"]
    standin.publish(chat_event("send the report"))
    [sent] = standin.wait(lambda: [m for m in standin.posted() if m.body.get("attachment")])
    assert sent.token == "ya29.ada" and sent.body["attachment"][0]["attachmentDataRef"]["resourceName"]
    assert standin.uploads == [("ya29.ada", "application/octet-stream", b"%PDF-1.4 fake")]
    stored = json.loads((home / "google_chat_user_tokens" / "ada@example.com.json").read_text())
    assert stored["token"] == "ya29.ada" and stored["refresh_token"] == "refresh-ada"
    assert (home / "google_chat_user_tokens" / "ada@example.com.json").stat().st_mode & 0o077 == 0
    standin.publish(chat_event("once more", email="bob@example.com", user="users/222"))
    notice = standin.wait(lambda: [m for m in standin.posted() if "/setup-files" in m.body.get("text", "")])
    assert "I couldn't attach **report.pdf**." in notice[0].body["text"]
    standin.wait(lambda: [m for m in standin.posted() if "Couldn't deliver the document attachment" in
                          (m.edits or [m.body.get("text", "")])[-1]])   # the gateway's notice follows, as on `main`
