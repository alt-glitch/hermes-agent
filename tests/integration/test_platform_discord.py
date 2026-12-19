"""Discord through the real gateway process against a local stand-in for Discord's REST API and
Gateway WebSocket (`discord_standin.py`), with `tests/e2e/fake_provider.py` as the model.

What a Discord user lives through: a DM is answered once, as a reply, in Discord's Markdown (a
table as bullets); a message Discord delivers again after a resume is answered once; in a server
channel a message without a mention is ignored, a mention opens a thread from the message and the
answer lands in it, and the thread then needs no mention; a free-response channel is answered in
place; a 429 is waited out and the message still arrives once; slash commands and buttons work; a
file comes in and goes out; a rejected token or a refused intent keeps Discord down and says why.
"""

import functools
import http.server
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from discord_standin import ALICE, BOB, BOT, CHAT, DM, GENERAL, LOUNGE, StandIn
from discord_voice_standin import SPEAKING, VoiceServer
from tests.integration.waiting import until

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_dc", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
TOKEN = "MTIz.discord-test-token"
pytestmark = pytest.mark.platforms("posix")

type World = Callable[..., tuple[StandIn, Path, Path]]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    procs: list[subprocess.Popen[bytes]] = []
    closers: list[Callable[[], None]] = []

    def start(steps: list[dict[str, Any]], *, env: str = "DISCORD_ALLOWED_USERS=111", token: str = TOKEN,
              privileged: bool = True, block: str = "", voice: VoiceServer | None = None) -> tuple[StandIn, Path, Path]:
        standin = StandIn(TOKEN, privileged=privileged)
        standin.voice = voice
        closers.append(standin.close)
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        home.mkdir()
        server = fake_provider.serve(steps, log)
        closers.append(server.shutdown)
        closers.append(server.server_close)
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"discord:\n  api_url: {standin.api}\n{block}")
        (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake\nDISCORD_BOT_TOKEN={token}\n{env}\n"
                                   "DISCORD_HOME_CHANNEL=700\nHERMES_DISCORD_TEXT_BATCH_DELAY_SECONDS=0.2\n")
        environ = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "DISCORD_"))}
        environ |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        if voice is not None:   # discord.py dials the voice server over TLS only: trust the stand-in's CA
            environ["SSL_CERT_FILE"] = str(voice.ca)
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
    _log_has(home, "discord connected as hermes")
    standin.connected()
    standin.wait(lambda: standin.called("PUT", r"/applications/900/commands"))


def _texts(standin: StandIn, channel: str | None = None) -> list[str]:
    return [m["content"] for m in standin.sent(channel)]


def test_a_dm_is_answered_once_as_a_reply_in_discord_markdown(world: World) -> None:
    table = "| Tool | Speed |\n|---|---|\n| hermes | fast |"
    standin, home, _log = world([{"text": f"**Hi** Alice\n\n{table}"}, {"text": "second"}])
    _ready(standin, home)
    asked = standin.user_says("hi there")
    standin.wait(lambda: standin.sent(DM))
    reply = standin.sent(DM)[0]
    assert reply["content"] == "**Hi** Alice\n\n**hermes**\n• Speed: fast"
    assert reply["message_reference"] == {"message_id": asked, "fail_if_not_exists": False}
    assert reply["allowed_mentions"] == {"parse": ["users"], "replied_user": True}
    assert standin.called("POST", rf"/channels/{DM}/typing")
    standin.replay_from(standin.seq_of(asked) - 1)   # Discord delivers the message again after a resume
    standin.drop()
    standin.wait(lambda: standin.resumes == 1)
    standin.user_says("and again")
    standin.wait(lambda: len(standin.sent(DM)) >= 2)
    time.sleep(1.0)
    assert _texts(standin, DM) == ["**Hi** Alice\n\n**hermes**\n• Speed: fast", "second"]
    commands = {c["name"]: c for c in standin.commands}
    assert {"new", "stop", "queue", "steer", "approve", "deny"} <= set(commands)
    assert commands["new"]["description"] == "Start a new conversation"
    assert commands["steer"]["options"][0]["name"] == "prompt" and commands["steer"]["options"][0]["required"]


def test_a_mention_opens_a_thread_and_the_thread_needs_no_mention(world: World) -> None:
    standin, home, _log = world([{"text": "in the thread"}, {"text": "still here"}])
    _ready(standin, home)
    standin.user_says("anyone around?", channel=GENERAL)
    asked = standin.user_says(f"<@{BOT['id']}> plan the launch", channel=GENERAL, mentions=[BOT])
    standin.wait(lambda: standin.sent(asked))
    opened = standin.called("POST", rf"/channels/{GENERAL}/messages/{asked}/threads")
    assert opened == [{"name": "plan the launch", "auto_archive_duration": 1440}]
    first = standin.sent(asked)[0]
    assert first["content"] == "in the thread" and "message_reference" not in first
    assert not standin.sent(GENERAL)
    standin.replay_from(standin.seq_of(asked) - 1)   # the mention is delivered again after a resume
    standin.drop()
    standin.wait(lambda: standin.resumes == 1)
    standin.user_says(f"<@{BOT['id']}> what about <@111>?", channel=GENERAL, author=BOB, mentions=[ALICE])
    standin.user_says("and the budget?", channel=asked)
    standin.wait(lambda: len(standin.sent(asked)) >= 2)
    time.sleep(1.0)
    assert _texts(standin, asked) == ["in the thread", "still here"]
    assert len(standin.called("POST", r"/channels/\d+/messages/\d+/threads")) == 1
    assert json.loads((home / "discord_threads.json").read_text()) == [asked]
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert f"agent:main:discord:thread:{asked}:{asked}" in keys


def test_a_free_response_channel_is_answered_in_place(world: World) -> None:
    standin, home, _log = world([{"text": "right here"}], env=f"DISCORD_ALLOWED_USERS=111\n"
                                                             f"DISCORD_FREE_RESPONSE_CHANNELS={CHAT}")
    _ready(standin, home)
    asked = standin.user_says("no mention needed", channel=CHAT)
    standin.wait(lambda: standin.sent(CHAT))
    assert standin.sent(CHAT)[0]["message_reference"]["message_id"] == asked
    assert not standin.called("POST", rf"/channels/{CHAT}/messages/\d+/threads")
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert f"agent:main:discord:group:{CHAT}:111" in keys


def test_a_rate_limit_is_waited_out_and_the_message_arrives_once(world: World) -> None:
    standin, home, _log = world([{"text": "after the wait"}])
    _ready(standin, home)
    standin.refuse("POST", rf"/channels/{DM}/messages", 429,
                   {"message": "You are being rate limited.", "retry_after": 1.5, "global": False},
                   {"Retry-After": "2", "X-RateLimit-Scope": "user"})
    began = time.monotonic()
    standin.user_says("hello?")
    standin.wait(lambda: standin.sent(DM))
    assert time.monotonic() - began >= 1.4   # the body's retry_after, not the header's whole seconds
    time.sleep(1.0)
    attempts = standin.called("POST", rf"/channels/{DM}/messages")
    assert len(attempts) == 2 and _texts(standin, DM) == ["after the wait"]


def test_slash_commands_and_buttons(world: World) -> None:
    standin, home, _log = world([])
    _ready(standin, home)
    standin.interaction(2, {"id": "1", "name": "stop", "type": 1})
    standin.wait(lambda: standin.sent(DM))
    assert standin.called("POST", r"/interactions/\d+/tok-\d+/callback")[0] == {"type": 5, "data": {"flags": 64}}
    assert _texts(standin, DM) == ["No active task to stop."]
    standin.wait(lambda: standin.called("PATCH", r"/webhooks/900/tok-\d+/messages/@original"))
    assert standin.called("PATCH", r"/webhooks/900/tok-\d+/messages/@original") == [{"content": "Stop requested~"}]
    standin.interaction(2, {"id": "2", "name": "new", "type": 1})
    standin.wait(lambda: any(m["components"] for m in standin.sent(DM)))
    card = next(m for m in standin.sent(DM) if m["components"])
    buttons = [b for row in card["components"] for b in row["components"]]
    assert [(b["style"], b["custom_id"].split(":")[1]) for b in buttons] == [(3, "once"), (1, "always"), (4, "cancel")]
    once = next(b["custom_id"] for b in buttons if ":once:" in b["custom_id"])
    standin.interaction(3, {"custom_id": once, "component_type": 2}, message=card)
    standin.wait(lambda: any("Session reset" in t or "New session" in t for t in _texts(standin, DM)))
    assert {"type": 6} in standin.called("POST", r"/interactions/\d+/tok-\d+/callback")


def test_a_pressed_approval_card_is_stamped_with_who_answered(world: World, tmp_path: Path) -> None:
    """`main`'s Discord after a press (`ExecApprovalView._resolve`, `_finalize_embed`): the command runs and the
    card is edited: the words kept, the embed green with "Approved once by <their name>" as its footer, every
    button disabled."""
    target = tmp_path / "work" / "victim"
    target.mkdir(parents=True)
    standin, home, _log = world([{"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]},
                                 {"text": "Removed."}])
    _ready(standin, home)
    standin.user_says("delete it")
    standin.wait(lambda: any(m["components"] for m in standin.sent(DM)), timeout=60)
    card = next(m for m in standin.sent(DM) if m["components"])
    once = next(b["custom_id"] for row in card["components"] for b in row["components"]
                if b["custom_id"].startswith("ea:once:"))
    standin.interaction(3, {"custom_id": once, "component_type": 2}, message=card)
    standin.wait(lambda: "Removed." in _texts(standin, DM), timeout=60)
    path = rf"/channels/{DM}/messages/{card['id']}"
    standin.wait(lambda: standin.called("PATCH", path), timeout=30)
    [edit] = standin.called("PATCH", path)
    assert edit["content"] == card["content"]
    assert edit["embeds"] == [{"type": "rich", "title": "⚠️ Hermes wants to run a command that needs your OK",
                               "color": 0x2ECC71,
                               "footer": {"text": f"Approved once by {ALICE['global_name']}"}}]
    assert [b["disabled"] for row in edit["components"] for b in row["components"]] == [True] * 4
    assert not target.exists()


def test_a_file_comes_in_and_a_file_goes_out(world: World, tmp_path: Path) -> None:
    picture = tmp_path / "chart.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    standin, home, log = world([{"text": f"Here it is:\nMEDIA:{picture}"}])
    _ready(standin, home)
    note = standin.attachment("notes.txt", b"the secret word is pineapple", "text/plain")
    standin.user_says("read this", attachments=[note])
    standin.wait(lambda: any(m["attachments"] for m in standin.sent(DM)))
    sent = next(m for m in standin.sent(DM) if m["attachments"])
    assert sent["attachments"][0]["filename"] == "chart.png"
    assert "Here it is:" in _texts(standin, DM)
    requests = [json.loads(line) for line in log.read_text().splitlines()]
    assert any("pineapple" in json.dumps(r["body"]) for r in requests)


@pytest.fixture
def served(tmp_path: Path) -> Iterator[str]:
    """`cat.png` and `dog.jpg` over HTTP on this host."""
    root = tmp_path / "served"
    root.mkdir()
    (root / "cat.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"c" * 64)
    (root / "dog.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"d" * 64)
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join()


def _pictures_reply(tmp_path: Path, served: str) -> str:
    for name in ("one.png", "two.png"):
        (tmp_path / name).write_bytes(b"\x89PNG\r\n\x1a\n" + name.encode() * 8)
    return (f"Two linked, two made:\n![a cat]({served}/cat.png)\n![]({served}/dog.jpg)\n"
            f"MEDIA:{tmp_path / 'one.png'}\nMEDIA:{tmp_path / 'two.png'}")


def _attached(standin: StandIn) -> list[tuple[str | None, list[str]]]:
    return [(m["content"] or None, [a["filename"] for a in m["attachments"]]) for m in standin.sent(DM)
            if m["attachments"]]


def test_a_replys_pictures_arrive_as_one_message_per_batch(world: World, tmp_path: Path, served: str) -> None:
    """`main`'s final reply: its linked pictures as one message (downloaded, named by place, the first alt as
    the text), then its image files as another (base `_deliver_attachments`)."""
    standin, home, _log = world([{"text": _pictures_reply(tmp_path, served)}],
                                block="security:\n  allow_private_urls: true\n")
    _ready(standin, home)
    standin.user_says("show me")
    standin.wait(lambda: len(_attached(standin)) >= 2)
    assert _texts(standin, DM)[0] == "Two linked, two made:"
    assert _attached(standin) == [("a cat", ["image_0.png", "image_1.jpg"]), (None, ["one.png", "two.png"])]


def test_a_streamed_replys_pictures_arrive_as_one_message(world: World, tmp_path: Path, served: str) -> None:
    """`main` after a streamed reply: its files and linked pictures as one batch, the files first
    (`run_notifications._deliver_media_from_response`)."""
    standin, home, _log = world([{"text": _pictures_reply(tmp_path, served)}],
                                block="security:\n  allow_private_urls: true\nstreaming:\n  enabled: true\n")
    _ready(standin, home)
    standin.user_says("show me")
    standin.wait(lambda: _attached(standin))
    assert _attached(standin) == [("a cat", ["one.png", "two.png", "image_2.png", "image_3.jpg"])]


def test_a_rejected_token_keeps_discord_down(world: World) -> None:
    standin, home, _log = world([], token="wrong")
    text = _log_has(home, "Discord bot token rejected")
    assert "regenerate it in the Discord Developer Portal and update DISCORD_BOT_TOKEN" in text
    assert standin.identifies == 0


def test_privileged_intents_not_enabled_keep_discord_down(world: World) -> None:
    standin, home, _log = world([], privileged=False)
    text = _log_has(home, "privileged Gateway Intents are not enabled")
    assert "Message Content Intent" in text
    state = home / "gateway_state.json"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and json.loads(state.read_text())["platforms"]["discord"]["state"] != "fatal":
        time.sleep(0.05)
    assert json.loads(state.read_text())["platforms"]["discord"]["state"] == "fatal"
    assert standin.identifies == 0


PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c63f8cfc0f01f0005010201a0f6a9e70000000049454e44ae426082")


def _model_calls(log: Path) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools")]


def test_a_picture_sent_while_a_turn_runs_interrupts_it_and_reaches_the_model(world: World) -> None:
    """An image attachment (Discord's attachment shape: url, content_type, size) sent while a turn runs
    in interrupt mode: not redirected (`main` redirects plain text only), the running turn stops, its
    cut answer is never sent, and the picture reaches the model as an image part with its text."""
    standin, home, log = world([{"text": "slow answer", "delay": 4}, {"text": "a red dot"}],
                               block="agent:\n  image_input_mode: native\n")
    _ready(standin, home)
    standin.user_says("first")
    until(lambda: _model_calls(log), timeout=20, why="the model was never asked")
    picture = standin.attachment("dot.png", PNG, "image/png")
    asked = standin.user_says("what about this?", attachments=[picture])
    standin.wait(lambda: "a red dot" in _texts(standin, DM))
    time.sleep(4.5)
    assert "slow answer" not in _texts(standin, DM)
    answer = next(m for m in standin.sent(DM) if m["content"] == "a red dot")
    assert answer["message_reference"]["message_id"] == asked
    user = [m for m in _model_calls(log)[-1]["messages"] if m["role"] == "user"][-1]["content"]
    assert isinstance(user, list), user
    kinds = [part["type"] for part in user]
    assert user[kinds.index("image_url")]["image_url"]["url"].startswith("data:image/png")
    assert any(part["type"] == "text" and "what about this?" in part["text"] for part in user)


FREE = f"DISCORD_ALLOWED_USERS=111\nDISCORD_FREE_RESPONSE_CHANNELS={CHAT}"
# A spoken reply: a short tone made by ffmpeg, as a TTS provider would make speech.
TTS = ("tts:\n  provider: tone\n  providers:\n    tone:\n      type: command\n      format: ogg\n"
       "      command: ffmpeg -loglevel error -f lavfi -i sine=frequency=440:duration=0.6 -c:a libopus -y "
       "{output_path}\n")


@pytest.fixture
def voice(tmp_path: Path) -> Iterator[VoiceServer]:
    server = VoiceServer(tmp_path)
    yield server
    server.close()


def _said(standin: StandIn, channel: str, text: str) -> str:
    """What the bot answered *text* with in *channel* (main's /voice texts)."""
    before = len(standin.sent(channel))
    standin.user_says(text, channel=channel)
    standin.wait(lambda: len(standin.sent(channel)) > before)
    return standin.sent(channel)[before]["content"]


def test_voice_channel_commands_answer_as_main_where_nothing_can_be_joined(world: World) -> None:
    standin, home, _log = world([], env=FREE)
    _ready(standin, home)
    assert _said(standin, DM, "/voice channel") == "This command only works in a Discord server."
    assert _said(standin, CHAT, "/voice channel") == "You need to be in a voice channel first."
    assert _said(standin, CHAT, "/voice leave") == "Not in a voice channel."
    toggled = _said(standin, CHAT, "/voice")
    assert toggled.startswith("Voice mode enabled.") and "**Live voice channels (Discord)**" in toggled
    assert "I'll join and speak my replies (listening isn't available on Discord yet)" in toggled
    assert not standin.bot_voice


def test_the_bot_joins_the_voice_channel_and_speaks_its_replies_there(world: World, voice: VoiceServer) -> None:
    """`main`'s `/voice channel`: the bot joins the person's voice channel and every reply in the chat is also
    played there (`play_tts`), instead of being posted as a voice file; `/voice leave` disconnects."""
    standin, home, _log = world([{"text": "Hello from the lounge"}], env=FREE, block=TTS, voice=voice)
    _ready(standin, home)
    standin.user_joins_voice(ALICE)
    joined = _said(standin, CHAT, "/voice channel")
    assert joined == ("Joined voice channel **Lounge**.\nI'll speak my replies there. Listening isn't available on "
                      "Discord yet, so keep typing here. Use /voice leave to disconnect.")
    assert standin.bot_voice[0]["channel_id"] == LOUNGE
    status = _said(standin, CHAT, "/voice status")
    assert status == "Voice mode: TTS (voice reply to all messages)\nVoice channel: #Lounge\nParticipants: 1\n  - Alice"
    standin.user_says("say hello", channel=CHAT)
    voice.wait(lambda: voice.packets >= 20)   # the reply's audio, as RTP: about 0.4 s of it
    assert voice.ops(SPEAKING) and voice.connections == 1
    assert "Hello from the lounge" in _texts(standin, CHAT)
    assert not [m for m in standin.sent(CHAT) if m["attachments"]]   # played, not posted as a voice file
    assert _said(standin, CHAT, "/voice leave") == "Left voice channel."
    standin.wait(lambda: standin.bot_voice[-1]["channel_id"] is None)
    modes = json.loads((home / "gateway_voice_mode.json").read_text())
    assert modes[f"discord:{CHAT}"] == "off"


def test_an_idle_voice_channel_is_left_with_mains_notice(world: World, voice: VoiceServer) -> None:
    standin, home, _log = world([], env=FREE, voice=voice,
                                block="  voice_channel_inactivity_timeout_seconds: 1\n")
    _ready(standin, home)
    standin.user_joins_voice(ALICE)
    assert _said(standin, CHAT, "/voice channel").startswith("Joined voice channel **Lounge**.")
    standin.wait(lambda: "Left voice channel (inactivity timeout)." in _texts(standin, CHAT))
    assert standin.bot_voice[-1]["channel_id"] is None
    assert json.loads((home / "gateway_voice_mode.json").read_text())[f"discord:{CHAT}"] == "off"
