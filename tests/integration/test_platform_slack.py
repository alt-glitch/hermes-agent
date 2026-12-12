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
            out.append(content if isinstance(content, str) else
                       " ".join(p.get("text", "") for p in content if p.get("type") == "text"))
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
    standin, home, log = world([{"text": "it is noon"}, {"text": "you're welcome"}])
    _connected(standin, home)
    standin.user_says("nobody asked the bot", channel="C1", channel_type="channel")
    asked = standin.user_says(f"<@{BOT_USER}> what time is it?", channel="C1", channel_type="channel")
    standin.user_says(f"<@{BOT_USER}> what time is it?", channel="C1", event_type="app_mention", ts=asked)
    standin.wait(lambda: standin.sent())
    first = standin.sent()[0]
    assert (first["channel"], first["thread_ts"], first["text"]) == ("C1", asked, "it is noon")
    standin.user_says("thanks!", channel="C1", channel_type="channel", thread_ts=asked)
    standin.wait(lambda: len(standin.sent()) >= 2)
    time.sleep(0.5)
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
