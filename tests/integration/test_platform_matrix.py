"""Matrix through the real gateway process against a local homeserver stand-in (`matrix_standin.py`),
with `tests/e2e/fake_provider.py` as the model.

What a Matrix user lives through: a DM is answered once with Markdown as HTML, also when the
homeserver delivers the batch again; in a room a message without a mention is ignored, a mention
is answered in a thread opened on it, and the thread then needs no mention; a choice is offered
as reactions the bot seeds and a user's reaction picks it; a rate limit
(`M_LIMIT_EXCEEDED` with `retry_after_ms`) is waited out and the message arrives once; a file
comes in and one goes out; an invite from someone who may use the bot is joined and a stranger's
is not; password login works; a rejected token, or encryption required, keeps Matrix down and says
why.
"""

import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from matrix_standin import BOT, PASSWORD, TOKEN, StandIn
from platform_world import World, log_says, platform_state, user_texts

pytestmark = pytest.mark.platforms("posix")
ALICE, BOB, MALLORY = "@alice:local", "@bob:local", "@mallory:elsewhere"
DM, ROOM = "!dm:local", "!team:local"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[tuple[World, StandIn]]:
    world, standin = World(tmp_path), StandIn()
    world.closers.append(standin.close)
    yield world, standin
    world.close()


def _start(world: World, standin: StandIn, steps: list[dict[str, Any]], *, env: dict[str, str] | None = None,
           token: str | None = TOKEN) -> tuple[Path, Path]:
    values = {"MATRIX_HOMESERVER": standin.url, "MATRIX_ALLOWED_USERS": f"{ALICE},{BOB}",
              "HERMES_MATRIX_TEXT_BATCH_DELAY_SECONDS": "0.2", **(env or {})}
    if token:
        values["MATRIX_ACCESS_TOKEN"] = token
    config = "platforms:\n  matrix:\n    home_channel:\n      chat_id: '!home:local'\n"
    return world.gateway(steps, config=config, env=values, strip=("MATRIX_",))


def _ready(standin: StandIn, home: Path) -> None:
    log_says(home, f"matrix connected as {BOT}")
    standin.listening()


def _keys(home: Path) -> set[str]:
    return set(json.loads((home / "sessions" / "sessions.json").read_text()))


def test_a_dm_is_answered_once_in_html_even_when_the_batch_comes_again(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    standin.room(DM, {ALICE: "Alice"})
    home, log = _start(gateway, standin, [{"text": "**Done.** See `notes.md`"}, {"text": "second"}])
    _ready(standin, home)
    standin.repeat_next_batch()   # the homeserver did not see the cursor advance: the batch comes twice
    asked = standin.say(DM, ALICE, "remind me at 5")
    standin.wait(lambda: standin.messages(DM))
    reply = standin.messages(DM)[0]
    assert reply["body"] == "**Done.** See `notes.md`"
    assert reply["format"] == "org.matrix.custom.html"
    assert reply["formatted_body"] == "<strong>Done.</strong> See <code>notes.md</code>"
    assert reply["m.relates_to"] == {"m.in_reply_to": {"event_id": asked}}
    time.sleep(1.0)
    standin.say(DM, ALICE, "and again")
    standin.wait(lambda: len(standin.messages(DM)) >= 2)
    time.sleep(1.0)
    assert [m["body"] for m in standin.messages(DM)] == ["**Done.** See `notes.md`", "second"]
    assert user_texts(log) == ["remind me at 5", "and again"]
    assert "agent:main:matrix:dm:!dm:local" in _keys(home)


def test_a_room_needs_a_mention_and_the_answer_opens_a_thread(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    standin.room(ROOM, {ALICE: "Alice", BOB: "Bob"}, name="Team")
    home, log = _start(gateway, standin, [{"text": "in the thread"}, {"text": "still here"}])
    _ready(standin, home)
    standin.say(ROOM, ALICE, "anyone around?")
    asked = standin.say(ROOM, ALICE, f"{BOT} plan the launch", **{"m.mentions": {"user_ids": [BOT]}})
    standin.wait(lambda: standin.messages(ROOM))
    first = standin.messages(ROOM)[0]
    assert first["body"] == "in the thread"
    assert first["m.relates_to"] == {"rel_type": "m.thread", "event_id": asked, "is_falling_back": True,
                                     "m.in_reply_to": {"event_id": asked}}
    standin.say(ROOM, BOB, "and the budget?", **{"m.relates_to": {"rel_type": "m.thread", "event_id": asked}})
    standin.wait(lambda: len(standin.messages(ROOM)) >= 2)
    time.sleep(1.0)
    assert [m["body"] for m in standin.messages(ROOM)] == ["in the thread", "still here"]
    assert user_texts(log) == ["[Alice] plan the launch", "[Bob] and the budget?"]   # a thread is shared
    assert json.loads((home / "matrix_threads.json").read_text()) == [asked]
    assert f"agent:main:matrix:group:!team:local:{asked}" in _keys(home)


def test_a_rate_limit_is_waited_out_and_the_message_arrives_once(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    standin.room(DM, {ALICE: "Alice"})
    home, _log = _start(gateway, standin, [{"text": "after the wait"}], env={"MATRIX_REACTIONS": "false"})
    _ready(standin, home)
    standin.refuse(429, "M_LIMIT_EXCEEDED", "Too Many Requests", retry_after_ms=1500)
    began = time.monotonic()
    standin.say(DM, ALICE, "hello?")
    standin.wait(lambda: standin.messages(DM))
    assert time.monotonic() - began >= 1.4
    time.sleep(1.0)
    assert [m["body"] for m in standin.messages(DM)] == ["after the wait"]
    sends = [c for c in standin.calls if c[0] == "PUT" and "/send/m.room.message/" in c[1]]
    assert len(sends) == 2


def test_a_choice_is_offered_as_reactions_and_a_reaction_picks_it(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    standin.room(DM, {ALICE: "Alice"})
    home, _log = _start(gateway, standin, [])
    _ready(standin, home)
    standin.say(DM, ALICE, "!new")
    standin.wait(lambda: len(standin.reactions()) >= 3)
    card = standin.messages(DM)[0]
    seeded = standin.reactions()
    target = seeded[0]["m.relates_to"]["event_id"]
    assert [r["m.relates_to"]["key"] for r in seeded] == ["✅", "♾️", "❌"]
    assert card["body"].endswith("\n\n✅ Approve Once\n♾️ Always Approve\n❌ Cancel\n\nReact to choose.")
    standin.event(DM, ALICE, "m.reaction", {"m.relates_to": {"rel_type": "m.annotation", "event_id": target,
                                                             "key": "✅"}})
    standin.wait(lambda: len(standin.messages(DM)) >= 2)
    assert "session" in standin.messages(DM)[-1]["body"].lower()


def test_a_reaction_answers_an_approval_and_the_bots_reactions_go(world: tuple[World, StandIn],
                                                                   tmp_path: Path) -> None:
    """`main`'s Matrix after a reaction answered an approval (`_handle_approval_reaction`): the command runs, the
    card's words stay as they were and the reactions the bot seeded on it are redacted (the person's stays)."""
    gateway, standin = world
    target = tmp_path / "work" / "victim"
    target.mkdir(parents=True)
    standin.room(DM, {ALICE: "Alice"})
    home, _log = _start(gateway, standin, [
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]}, {"text": "Removed."}])
    _ready(standin, home)
    standin.say(DM, ALICE, "delete it")
    standin.wait(lambda: any(r["m.relates_to"]["key"] == "❌" for r in standin.reactions()), timeout=60)
    card = next(r["m.relates_to"]["event_id"] for r in standin.reactions() if r["m.relates_to"]["key"] == "✅")
    seeded = [ident for ident, r in zip(standin.event_ids("m.reaction"), standin.reactions(), strict=True)
              if r["m.relates_to"]["event_id"] == card]
    assert len(seeded) == 4   # ✅ 🌀 ♾️ ❌ (the processing 👀 is on the person's message)
    standin.event(DM, ALICE, "m.reaction", {"m.relates_to": {"rel_type": "m.annotation", "event_id": card,
                                                             "key": "✅"}})
    standin.wait(lambda: any(m["body"] == "Removed." for m in standin.messages(DM)), timeout=60)
    standin.wait(lambda: set(seeded) <= set(standin.redacted), timeout=30)
    assert not [m for m in standin.messages(DM) if m.get("m.relates_to", {}).get("rel_type") == "m.replace"]
    assert not target.exists()


def test_a_file_comes_in_and_a_file_goes_out(world: tuple[World, StandIn], tmp_path: Path) -> None:
    gateway, standin = world
    picture = tmp_path / "chart.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    standin.room(DM, {ALICE: "Alice"})
    home, log = _start(gateway, standin, [{"text": f"Here it is:\nMEDIA:{picture}"}])
    _ready(standin, home)
    standin.media["mxc://local/notes"] = (b"the secret word is pineapple", "notes.txt")
    standin.event(DM, ALICE, "m.room.message", {"msgtype": "m.file", "body": "notes.txt", "url": "mxc://local/notes",
                                                "info": {"mimetype": "text/plain", "size": 28}})
    standin.wait(lambda: any(m["msgtype"] == "m.image" for m in standin.messages(DM)))
    image = next(m for m in standin.messages(DM) if m["msgtype"] == "m.image")
    assert image["body"] == "chart.png" and image["info"] == {"mimetype": "image/png", "size": 72}
    assert standin.media[image["url"]][0] == picture.read_bytes()
    assert "Here it is:" in [m["body"] for m in standin.messages(DM)]
    cached = [p for p in (home / "cache").rglob("*") if p.is_file()]
    assert any(p.read_bytes() == b"the secret word is pineapple" for p in cached)
    assert any("notes.txt" in text for text in user_texts(log))


def test_an_invite_from_a_user_is_joined_and_a_strangers_is_not(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, _log = _start(gateway, standin, [])
    _ready(standin, home)
    standin.invite("!new:local", ALICE, direct=True)
    standin.invite("!spam:elsewhere", MALLORY)
    standin.wait(lambda: any(c[1] == "/_matrix/client/v3/join/%21new%3Alocal" for c in standin.calls))
    time.sleep(1.0)
    joined = [c[1] for c in standin.calls if c[1].startswith("/_matrix/client/v3/join/")]
    assert joined == ["/_matrix/client/v3/join/%21new%3Alocal"]
    assert standin.direct == {ALICE: ["!new:local"]}
    text = log_says(home, "rejecting")
    assert "rejecting invite to !spam:elsewhere from unauthorized user @mallory:elsewhere" in text


def test_password_login_works(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    standin.room(DM, {ALICE: "Alice"})
    home, _log = _start(gateway, standin, [{"text": "logged in"}], token=None,
                        env={"MATRIX_USER_ID": BOT, "MATRIX_PASSWORD": PASSWORD})
    _ready(standin, home)
    standin.say(DM, ALICE, "hi")
    standin.wait(lambda: standin.messages(DM))
    assert standin.messages(DM)[0]["body"] == "logged in"
    logins = [c[2] for c in standin.calls if c[1] == "/_matrix/client/v3/login"]
    assert logins == [{"type": "m.login.password", "password": PASSWORD, "initial_device_display_name": "Hermes Agent",
                       "identifier": {"type": "m.id.user", "user": BOT}}]


def test_a_rejected_token_keeps_matrix_down_and_says_why(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, _log = _start(gateway, standin, [], token="syt_wrong")
    text = log_says(home, "matrix stays down")
    assert "Matrix rejected the credentials (check MATRIX_ACCESS_TOKEN and MATRIX_HOMESERVER)" in text
    assert "M_UNKNOWN_TOKEN" in text
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and platform_state(home, "matrix") != "fatal":
        time.sleep(0.05)
    assert platform_state(home, "matrix") == "fatal"
    assert not [c for c in standin.calls if c[1] == "/_matrix/client/v3/sync"]


def test_required_encryption_keeps_matrix_down_and_says_why(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, _log = _start(gateway, standin, [], env={"MATRIX_E2EE_MODE": "required"})
    text = log_says(home, "matrix stays down")
    assert "Matrix end-to-end encryption (MATRIX_E2EE_MODE=required) is not available" in text
    assert not standin.calls
