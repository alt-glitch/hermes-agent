"""Slack through the real gateway process against a local stand-in for Slack (`slack_standin.py`:
the Web API, file hosting and Socket Mode), with `tests/e2e/fake_provider.py` as the model.

What a Slack user sees: a DM is answered once, in the thread under their message, as mrkdwn, even
when Slack delivers the event again; in a channel a message without a mention is ignored, a
mention is answered in a thread with the mention left out of what the model reads, and a follow-up
in that thread needs no mention; a rate limit is waited out and the answer still arrives once; a
slash command's reply replaces its "Running" line, seen only by its sender; `!new` asks with
Block Kit buttons and a press is acknowledged and acted on; a file sent in reaches the model and
a file the model names is uploaded into the thread; a rejected token keeps Slack down and says why.
"""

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
from slack_standin import BOT_USER, StandIn

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_slack", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
BOT, APP = "xoxb-test-bot", "xapp-test-app"
pytestmark = pytest.mark.platforms("posix")

type World = Callable[..., tuple[StandIn, Path, Path]]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    procs: list[subprocess.Popen[bytes]] = []
    closers: list[Callable[[], None]] = []
    standin = StandIn(BOT, APP)
    closers.append(standin.close)

    def start(steps: list[dict[str, Any]], *, token: str = BOT, extra: str = "") -> tuple[StandIn, Path, Path]:
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        home.mkdir()
        server = fake_provider.serve(steps, log)

        def stop() -> None:
            server.shutdown()
            server.server_close()

        closers.append(stop)
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"slack:\n  base_url: {standin.url}/api\n{extra}")
        (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake\nSLACK_BOT_TOKEN={token}\nSLACK_APP_TOKEN={APP}\n"
                                   "SLACK_ALLOWED_USERS=U1,U2\nSLACK_HOME_CHANNEL=C0HOME\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "SLACK_"))}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, cwd=home,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return standin, home, log

    def restart() -> None:
        """Stop the gateway and start a fresh process on the same home (its memory gone)."""
        last = procs[-1]
        last.terminate()
        last.wait(timeout=20)
        home = tmp_path / "home"
        (home / "logs" / "gateway.log").write_text("")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "SLACK_"))}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, cwd=home,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

    start.restart = restart  # type: ignore[attr-defined]
    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=20)
    for close in reversed(closers):
        close()


def _log_says(home: Path, needle: str, timeout: float = 30) -> str:
    deadline = time.monotonic() + timeout
    log = home / "logs" / "gateway.log"
    while time.monotonic() < deadline:
        text = log.read_text() if log.exists() else ""
        if needle in text:
            return text
        time.sleep(0.05)
    raise AssertionError(f"{needle!r} never logged:\n" + (log.read_text() if log.exists() else ""))


def _connected(standin: StandIn, home: Path) -> None:
    _log_says(home, "slack connected as")
    standin.wait(lambda: standin._socket is not None)


def _user_texts(log: Path) -> list[str]:
    """What the model was sent as the user's turns, in order."""
    out: list[str] = []
    for line in log.read_text().splitlines() if log.exists() else ():
        body = json.loads(line)["body"]
        if body.get("tools"):
            content = [m for m in body["messages"] if m["role"] == "user"][-1]["content"]
            out.append(fake_provider.words(content if isinstance(content, str) else
                                           " ".join(p.get("text", "") for p in content if p.get("type") == "text")))
    return out


def test_a_dm_is_answered_once_in_its_thread_as_mrkdwn(world: World) -> None:
    standin, home, log = world([{"text": "**Hello** <b> & *you* ~~old~~"}, {"text": "second"}])
    _connected(standin, home)
    asked = standin.user_says("hi there")
    standin.wait(lambda: standin.sent())
    reply = standin.sent()[0]
    assert reply["channel"] == "D1" and reply["thread_ts"] == asked and reply["mrkdwn"] == "true"
    assert reply["text"] == "*Hello* &lt;b&gt; &amp; _you_ ~old~"
    status = standin.sent("agents.sessions.setStatus")
    assert status and status[0]["status"] == "is thinking..." and status[0]["thread_ts"] == asked
    standin.redeliver(asked)
    standin.user_says("and again", thread_ts=asked)
    standin.wait(lambda: len(standin.sent()) >= 2)
    time.sleep(0.5)
    assert [m["text"] for m in standin.sent()] == ["*Hello* &lt;b&gt; &amp; _you_ ~old~", "second"]
    assert _user_texts(log)[0].endswith("hi there")
    assert len(standin.acks) >= 3 and {a["envelope_id"] for a in standin.acks} >= set(standin.envelopes)


def test_a_channel_answers_mentions_in_a_thread_and_follows_it(world: World) -> None:
    # The follow-up can arrive while the first turn still runs (its reply is visible before the turn ends): queued,
    # it is answered after it; in the default interrupt mode it would redirect the turn (users' flake, 12-15).
    standin, home, log = world([{"text": "it is noon"}, {"text": "you're welcome"}],
                               extra="display:\n  busy_input_mode: queue\n")
    _connected(standin, home)
    standin.user_says("nobody asked the bot", channel="C1", channel_type="channel")
    asked = standin.user_says(f"<@{BOT_USER}> what time is it?", channel="C1", channel_type="channel")
    standin.user_says(f"<@{BOT_USER}> what time is it?", channel="C1", event_type="app_mention", ts=asked)
    standin.wait(lambda: standin.sent())
    first = standin.sent()[0]
    assert (first["channel"], first["thread_ts"], first["text"]) == ("C1", asked, "it is noon")
    standin.user_says("thanks!", channel="C1", channel_type="channel", thread_ts=asked)
    standin.wait(lambda: len(standin.sent()) >= 2)
    assert [(m["thread_ts"], m["text"]) for m in standin.sent()] == [(asked, "it is noon"), (asked, "you're welcome")]
    texts = _user_texts(log)
    assert len(texts) == 2 and texts[0].endswith("what time is it?") and "<@" not in texts[0]
    assert texts[1].endswith("thanks!")


def test_a_thread_with_a_conversation_is_followed_after_a_restart(world: World) -> None:
    """An unmentioned reply in a thread the agent talks in is answered after the gateway restarted
    and forgot which threads it took part in: the thread's conversation is in the route store
    (`main`'s active-session check, adapter.py:4178). A reply in a thread without one is ignored."""
    standin, home, log = world([{"text": "on it"}, {"text": "glad to help"}])
    _connected(standin, home)
    root = standin.user_says("plans for the week?", channel="C1", channel_type="channel")
    standin.user_says(f"<@{BOT_USER}> can you help?", channel="C1", channel_type="channel", thread_ts=root)
    standin.wait(lambda: standin.sent())
    world.restart()  # type: ignore[attr-defined]
    _connected(standin, home)
    other = standin.user_says("unrelated", channel="C1", channel_type="channel")
    standin.user_says("not for you", channel="C1", channel_type="channel", thread_ts=other)
    standin.user_says("thanks!", channel="C1", channel_type="channel", thread_ts=root)
    standin.wait(lambda: len([m for m in standin.sent() if m["channel"] == "C1"]) >= 3)   # + the shutdown notice
    time.sleep(1.0)
    in_channel = [m for m in standin.sent() if m["channel"] == "C1" and not m["text"].startswith("⚠️")]
    assert [(m.get("thread_ts"), m["text"]) for m in in_channel] == [(root, "on it"), (root, "glad to help")]
    assert [t.rsplit(" ", 1)[-1] for t in _user_texts(log)] == ["help?", "thanks!"]


def test_a_rate_limit_is_waited_out_and_the_answer_arrives_once(world: World) -> None:
    standin, home, _log = world([{"text": "patience pays"}])
    _connected(standin, home)
    standin.refuse("chat.postMessage", "ratelimited", status=429, retry_after=1)
    standin.user_says("hello?")
    standin.wait(lambda: len(standin.sent()) >= 2, timeout=20)
    time.sleep(1.0)
    posted = [m for m in standin.messages.values() if m.get("user") == BOT_USER]
    assert [m["text"] for m in posted] == ["patience pays"]


def test_a_slash_command_reply_is_seen_by_its_sender_only(world: World) -> None:
    standin, home, _log = world([])
    _connected(standin, home)
    trigger = standin.slash("/stop", channel="C1")
    standin.wait(lambda: standin.responses)
    ack = next(a for a in standin.acks if standin.envelopes[a["envelope_id"]]["type"] == "slash_commands")
    assert ack["payload"] == {"response_type": "ephemeral", "text": "Running `/stop`…"}
    assert standin.responses == [(trigger, {"response_type": "ephemeral", "replace_original": True,
                                            "text": "No active task to stop."})]
    time.sleep(0.5)
    assert not standin.sent()


def test_slack_menu_aliases_dispatch_without_starting_a_turn(world: World) -> None:
    standin, home, log = world([])
    _connected(standin, home)
    trigger = standin.slash("/hermes", "q")
    standin.wait(lambda: standin.responses)
    sent_to, response = standin.responses[0]
    assert sent_to == trigger and "Usage: /queue" in response["text"]
    standin.user_says("!s")
    standin.wait(lambda: standin.sent())
    assert "Usage: /steer" in standin.sent()[-1]["text"]
    assert not _user_texts(log)


def test_new_asks_with_buttons_and_a_press_resets(world: World) -> None:
    standin, home, _log = world([{"text": "first answer"}])
    _connected(standin, home)
    standin.user_says("remember me")
    standin.wait(lambda: standin.sent())
    standin.user_says("!new")
    standin.wait(lambda: any(m.get("blocks") for m in standin.sent()))
    card = next(m for m in standin.messages.values() if m.get("blocks"))
    buttons = [e for block in card["blocks"] if block["type"] == "actions" for e in block["elements"]]
    assert [b["value"].split(":")[:2] for b in buttons] == [["sc", "once"], ["sc", "always"], ["sc", "cancel"]]
    assert buttons[0]["style"] == "primary" and buttons[2]["style"] == "danger"
    count = len(standin.sent())
    standin.press(card, buttons[0]["value"])
    standin.wait(lambda: len(standin.sent()) > count)
    assert any(a["envelope_id"] in standin.envelopes and standin.envelopes[a["envelope_id"]]["type"] == "interactive"
               for a in standin.acks)
    assert standin.sent()[-1]["text"].startswith("✨")


def test_a_pressed_approval_card_shows_who_answered_and_loses_its_buttons(world: World, tmp_path: Path) -> None:
    """`main`'s Slack after a press (`_handle_approval_action`, `_finalize_interactive_message`): the command runs
    and the card is updated: its section without the deadline line, a context line "✅ Approved once by Alice"
    (the clicker's name), no buttons; the update's text is that line."""
    target = tmp_path / "work" / "victim"
    target.mkdir(parents=True)
    standin, home, _log = world([{"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]},
                                 {"text": "Removed."}])
    _connected(standin, home)
    standin.user_says("delete it")
    standin.wait(lambda: any(m.get("blocks") for m in standin.sent()), timeout=60)
    card = dict(next(m for m in standin.messages.values() if m.get("blocks")))
    section = card["blocks"][0]["text"]["text"]
    deadline = "\n\nIf you don't answer within 5 minutes it will NOT run."
    assert section.endswith(deadline)
    once = next(e["value"] for block in card["blocks"] if block["type"] == "actions" for e in block["elements"]
                if e["value"].startswith("ea:once:"))
    standin.press(card, once)
    standin.wait(lambda: any(m["text"] == "Removed." for m in standin.sent()), timeout=60)
    standin.wait(lambda: standin.sent("chat.update"), timeout=30)
    [update] = standin.sent("chat.update")
    assert update["ts"] == card["ts"] and update["text"] == "✅ Approved once by Alice"
    assert update["blocks"] == [{"type": "section", "text": {"type": "mrkdwn", "text": section.removesuffix(deadline)}},
                                {"type": "context", "elements": [{"type": "mrkdwn", "text": "✅ Approved once by Alice"}]}]
    assert not target.exists()


def test_files_in_and_out(world: World, tmp_path: Path) -> None:
    report = tmp_path / "report.txt"
    report.write_text("the numbers\n")
    standin, home, log = world([{"text": f"Here it is.\nMEDIA:{report}"}])
    _connected(standin, home)
    standin.files["/files-pri/T1-F9/notes.txt"] = b"call mom at five\n"
    asked = standin.user_says("read this", files=[{
        "id": "F9", "name": "notes.txt", "mimetype": "text/plain", "size": 17,
        "url_private_download": f"{standin.url}/files-pri/T1-F9/notes.txt"}])
    standin.wait(lambda: standin.sent("files.completeUploadExternal"))
    assert standin.downloads == [("/files-pri/T1-F9/notes.txt", BOT)]
    assert "call mom at five" in _user_texts(log)[0]
    done = standin.sent("files.completeUploadExternal")[0]
    assert done["channel_id"] == "D1" and done["thread_ts"] == asked
    assert list(standin.uploads.values()) == [b"the numbers\n"]


def test_a_rejected_token_keeps_slack_down(world: World) -> None:
    standin, home, _log = world([], token="xoxb-wrong")
    text = _log_says(home, "Slack bot token rejected")
    assert "invalid_auth" in text and "SLACK_BOT_TOKEN" in text
    time.sleep(0.5)
    assert not standin.sent("apps.connections.open")


# --- emoji reactions (`main`'s `_handle_slack_reaction`, 9c9b057b73 and 558dab0e3e) ------------------------------
# A profile's hooks hear every reaction a person adds or takes back (`reaction:added`, `reaction:removed`), with
# `main`'s context, whether or not it starts a turn; the bot's own reactions never reach them. Turns are opt-in with
# `reaction_triggers`: off by default; `true` lets any emoji on the bot's own message start one, in that message's
# thread, reading `reaction:added:<emoji>` from the reactor; a list lets those emoji start one on any message. The
# reply goes to the reacted-to conversation's thread, never under the reaction's own id (no message has it).

HOOK = """name: reactions
events: ["reaction:*"]
"""
HANDLER = """import json, pathlib
def handle(event_type, context):
    with open(pathlib.Path(__file__).parent / "heard.jsonl", "a") as out:
        out.write(json.dumps({"event": event_type, **{k: v for k, v in context.items() if k != "raw_event"},
                              "raw_type": context["raw_event"]["type"]}) + "\\n")
"""


def _hooks(home: Path) -> Path:
    folder = home / "hooks" / "reactions"
    folder.mkdir(parents=True)
    (folder / "HOOK.yaml").write_text(HOOK)
    (folder / "handler.py").write_text(HANDLER)
    return folder / "heard.jsonl"


def _heard(path: Path, count: int, timeout: float = 30) -> list[dict]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        lines = path.read_text().splitlines() if path.exists() else []
        if len(lines) >= count:
            return [json.loads(line) for line in lines]
        time.sleep(0.05)
    raise AssertionError(f"the hook heard {path.read_text() if path.exists() else 'nothing'}")


@pytest.mark.parametrize("triggers", ["", "  reaction_triggers: true\n"])
def test_hooks_hear_every_reaction_and_true_routes_only_the_bots_own(world: World, triggers: str) -> None:
    standin, home, log = world([{"text": "first answer"}, {"text": "about your thumbs up"}, {"text": "taken back"}],
                               extra=triggers)
    heard = _hooks(home)
    _connected(standin, home)
    asked = standin.user_says("hi there")
    standin.wait(lambda: len(standin.sent()) == 1)
    answer = next(m for m in list(standin.messages.values()) if m.get("user") == BOT_USER)
    mine = standin.messages[("D1", asked)]
    standin.react(mine, "eyes")                          # on the person's own message: heard, never a turn
    standin.react(answer, "thumbsup")                    # on the bot's answer: a turn when triggers are on
    got = _heard(heard, 2)
    if triggers:
        standin.wait(lambda: len(standin.sent()) == 2)
    standin.react(answer, "thumbsup", removed=True)
    got = _heard(heard, 3)
    assert [(h["event"], h["reaction"], h["message_ts"]) for h in got] == [
        ("reaction:added", "eyes", asked), ("reaction:added", "thumbsup", answer["ts"]),
        ("reaction:removed", "thumbsup", answer["ts"])]
    assert got[0] | {"event_ts": None} == {
        "event": "reaction:added", "platform": "slack", "event_name": "reaction:added", "reaction": "eyes",
        "user_id": "U1", "item_user_id": "U1", "item_type": "message", "channel_id": "D1", "message_ts": asked,
        "team_id": "T1", "event_ts": None, "raw_type": "reaction_added"}
    if not triggers:   # a later message in the same thread is answered after anything the reactions started
        standin.user_says("next", thread_ts=asked)
        standin.wait(lambda: len(standin.sent()) == 2)
        assert _user_texts(log) == ["hi there", "next"]
        return
    standin.wait(lambda: len(standin.sent()) == 3)
    assert _user_texts(log) == ["hi there", "reaction:added:👍", "reaction:removed:👍"]
    replies = standin.sent()[1:]
    assert {reply.get("thread_ts") for reply in replies} == {asked}   # the conversation's thread, not the reaction's


def test_a_list_routes_those_emoji_on_any_message(world: World) -> None:
    standin, home, log = world([{"text": "first answer"}, {"text": "on it"}],
                               extra="  reaction_triggers: [white_check_mark]\n")
    _hooks(home)
    _connected(standin, home)
    asked = standin.user_says("hi there")
    standin.wait(lambda: len(standin.sent()) == 1)
    mine = standin.messages[("D1", asked)]
    standin.react(mine, "eyes")                          # not listed: no turn
    standin.react(mine, "white_check_mark")              # listed, on the person's message: a turn
    standin.wait(lambda: len(standin.sent()) == 2)
    assert _user_texts(log) == ["hi there", "reaction:added:✅"]
    assert standin.sent()[1].get("thread_ts") == asked


# --- a captioned /queue or /steer keeps what it carries (harness 31; `main` cb77a97eef, 01c3262c4e) -------------------

NOTES = {"id": "F9", "name": "notes.txt", "mimetype": "text/plain", "size": 17,
         "url_private_download": "/files-pri/T1-F9/notes.txt"}


def test_an_idle_queue_caption_keeps_its_file(world: World) -> None:
    standin, home, log = world([{"text": "Summarised."}])
    _connected(standin, home)
    standin.files["/files-pri/T1-F9/notes.txt"] = b"call mom at five\n"
    standin.user_says("!queue summarize this", files=[{**NOTES, "url_private_download":
                                                      f"{standin.url}{NOTES['url_private_download']}"}])
    standin.wait(lambda: len(standin.sent()) == 1)
    asked = _user_texts(log)[0]
    assert "summarize this" in asked and "call mom at five" in asked


def test_a_busy_steer_with_a_file_is_queued_whole_never_steered(world: World) -> None:
    release = threading.Event()
    standin, home, log = world([{"text": "First done.", "until": release}, {"text": "Read the notes."}])
    _connected(standin, home)
    standin.files["/files-pri/T1-F9/notes.txt"] = b"call mom at five\n"
    asked = standin.user_says("start something long")
    standin.wait(lambda: len(_user_texts(log)) == 1)
    standin.user_says("!steer and read this", thread_ts=asked,
                      files=[{**NOTES, "url_private_download": f"{standin.url}{NOTES['url_private_download']}"}])
    standin.wait(lambda: any("queued" in m.get("text", "").lower() for m in standin.sent()))
    release.set()
    standin.wait(lambda: len(_user_texts(log)) == 2)
    first, second = _user_texts(log)
    assert "call mom at five" not in first   # the running turn was not steered with the words alone
    assert "and read this" in second and "call mom at five" in second


def test_a_redelivered_reaction_is_heard_once(world: World) -> None:
    """Slack sends an event again when its acknowledgement came late (a slow hook); the hooks hear it once."""
    standin, home, _log = world([{"text": "first answer"}])
    heard = _hooks(home)
    _connected(standin, home)
    asked = standin.user_says("hi there")
    standin.wait(lambda: len(standin.sent()) == 1)
    standin.react(standin.messages[("D1", asked)], "eyes")
    _heard(heard, 1)
    with standin.lock:
        frame = next(f for f in standin.envelopes.values() if (f["payload"].get("event") or {}).get("reaction"))
    again = standin.push(frame["type"], frame["payload"], retry=1)
    standin.wait(lambda: any(a.get("envelope_id") == again for a in standin.acks))
    standin.react(standin.messages[("D1", asked)], "tada")   # a later reaction is still heard
    assert [h["reaction"] for h in _heard(heard, 2)] == ["eyes", "tada"]
