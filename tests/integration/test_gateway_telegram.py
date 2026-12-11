"""Telegram through the real gateway process against a local stand-in for the Bot API
(`telegram_standin.py`), with `tests/e2e/fake_provider.py` as the model.

What a Telegram user sees: the answer arrives as an HTML-formatted reply to their message; an
update Telegram delivers again is answered once; a forum topic's answer goes to the topic; a 429
is waited out and the message still arrives once; a message Telegram cannot parse is resent as
plain text; a second gateway with the same bot token (another profile) leaves Telegram alone
instead of fighting over `getUpdates`; a rejected token keeps the platform down and says why.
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
from telegram_standin import StandIn

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_tg", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
TOKEN = "123456:TEST-token"
pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[Callable[..., tuple[StandIn, Path, Path]]]:
    procs: list[subprocess.Popen[bytes]] = []
    closers: list[Callable[[], None]] = []
    standin = StandIn(TOKEN)
    closers.append(standin.close)

    def start(steps: list[dict[str, Any]], *, name: str = "home", allow: str = "TELEGRAM_ALLOWED_USERS=111",
              token: str = TOKEN, config: str = "") -> tuple[StandIn, Path, Path]:
        home, log = tmp_path / name, tmp_path / f"{name}-requests.jsonl"
        home.mkdir()
        server = fake_provider.serve(steps, log)
        closers.append(lambda: (server.shutdown(), server.server_close()))
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"telegram:\n  base_url: {standin.url}\n{config}")
        (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake\nTELEGRAM_BOT_TOKEN={token}\n{allow}\n"
                                   "TELEGRAM_HOME_CHANNEL=999\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "TELEGRAM_"))}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, cwd=home,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return standin, home, log

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=20)
    for close in reversed(closers):
        close()


def _connected(home: Path, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    log = home / "logs" / "gateway.log"
    while time.monotonic() < deadline:
        if log.exists() and "telegram connected as" in log.read_text():
            return
        time.sleep(0.05)
    raise AssertionError("telegram never connected:\n" + (log.read_text() if log.exists() else ""))


def test_a_message_is_answered_once_as_an_html_reply(world) -> None:
    standin, home, _log = world([{"text": "**Hello** Alice <3"}, {"text": "second"}])
    _connected(home)
    asked = standin.user_says("hi there")
    standin.wait(lambda: standin.sent())
    reply = standin.sent()[0]
    assert reply["chat_id"] == "111" and reply["parse_mode"] == "HTML"
    assert reply["text"] == "<b>Hello</b> Alice &lt;3"
    assert reply["reply_parameters"]["message_id"] == asked
    assert any(name == "sendChatAction" for name, _ in standin.calls)
    standin.replay(asked)
    standin.user_says("and again")
    standin.wait(lambda: len(standin.sent()) >= 2)
    time.sleep(0.5)
    assert [m["text"] for m in standin.sent()] == ["<b>Hello</b> Alice &lt;3", "second"]
    commands = [p for name, p in standin.calls if name == "setMyCommands"]
    assert {c["scope"]["type"] for c in commands} == {"default", "all_private_chats", "all_group_chats"}
    assert {"new", "stop", "queue", "steer"} <= {c["command"] for c in commands[0]["commands"]}


def test_topic_flood_wait_and_unparseable_text(world) -> None:
    standin, home, _log = world([{"text": "in the topic"}, {"text": "plain <b>please"}])
    _connected(home)
    standin.refuse("sendMessage", 429, "Too Many Requests: retry after 3", retry_after=3)
    standin.user_says("topic question", chat=-100222, chat_type="supergroup", thread=7, forum=True)
    standin.wait(lambda: len(standin.sent()) >= 2)  # the refused one, then the one sent after the wait
    time.sleep(1.5)
    assert len(standin.messages) == 1
    sends = [at for (name, _), at in zip(standin.calls, standin.stamps, strict=True) if name == "sendMessage"]
    assert sends[1] - sends[0] >= 2.9, sends   # Telegram's retry_after (3 s) was waited out (main 7ac9088d5c)
    topic = standin.sent()[-1]
    assert topic["message_thread_id"] == 7 and topic["chat_id"] == "-100222" and topic["text"] == "in the topic"
    standin.refuse("sendMessage", 400, "Bad Request: can't parse entities: unsupported start tag")
    standin.user_says("format this")
    standin.wait(lambda: len(standin.messages) >= 2)
    last = standin.sent()[-1]
    assert "parse_mode" not in last and last["text"] == "plain <b>please"


def test_one_bot_token_one_gateway(world, tmp_path: Path) -> None:
    standin, first, _log = world([{"text": "from the first"}])
    _connected(first)
    _standin, second, _log2 = world([{"text": "from the second"}], name="other")
    log = second / "logs" / "gateway.log"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not (log.exists() and "is already serving this telegram bot token"
                                               in log.read_text()):
        time.sleep(0.05)
    assert "is already serving this telegram bot token" in log.read_text()
    state_file = second / "gateway_state.json"
    def telegram_state() -> str:
        return json.loads(state_file.read_text())["platforms"]["telegram"]["state"]

    while time.monotonic() < deadline and telegram_state() != "fatal":
        time.sleep(0.05)
    assert telegram_state() == "fatal"
    standin.user_says("who answers?")
    standin.wait(lambda: standin.sent())
    time.sleep(0.5)
    assert [m["text"] for m in standin.sent()] == ["from the first"]


def test_a_rejected_token_keeps_telegram_down(world) -> None:
    standin, home, _log = world([], token="999:WRONG")
    log = home / "logs" / "gateway.log"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not (log.exists() and "Telegram bot token rejected" in log.read_text()):
        time.sleep(0.05)
    assert "generate a new one with @BotFather" in log.read_text()
    assert not [name for name, _ in standin.calls if name == "getUpdates"]


def test_a_stranger_pairs_and_is_answered_after_approval(world) -> None:
    standin, home, _log = world([{"text": "welcome aboard"}], allow="")
    _connected(home)
    standin.user_says("hello?", chat=555, user=555)
    standin.wait(lambda: standin.sent())
    reply = standin.sent()[0]["text"]
    assert reply.startswith("Hi! I don't recognize you yet")
    code = reply.split("Your pairing code: <code>")[1].split("</code>")[0]
    assert f"hermes pairing approve telegram {code}" in reply
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home)}
    listed = subprocess.run([HERMES, "pairing", "list"], env=env, capture_output=True, text=True).stdout
    assert "Pending Pairing Requests (1):" in listed and "555" in listed and "Alice" in listed
    approved = subprocess.run([HERMES, "pairing", "approve", "telegram", code.lower()], env=env,
                              capture_output=True, text=True).stdout
    assert "Approved! User Alice (555) on telegram can now use the bot~" in approved
    standin.user_says("now?", chat=555, user=555)
    standin.wait(lambda: len(standin.sent()) >= 2)
    assert standin.sent()[-1]["text"] == "welcome aboard"


def test_with_an_allowlist_a_stranger_hears_nothing(world) -> None:
    standin, home, _log = world([{"text": "for the owner"}])
    _connected(home)
    standin.user_says("let me in", chat=555, user=555)
    standin.user_says("hi", chat=111, user=111)
    standin.wait(lambda: standin.sent())
    time.sleep(0.5)
    assert [(m["chat_id"], m["text"]) for m in standin.sent()] == [("111", "for the owner")]


PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c63f8cfc0f01f0005010201a0f6a9e70000000049454e44ae426082")


def _model_calls(log: Path) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools")]


def _calls_reach(log: Path, count: int, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while len(_model_calls(log)) < count:
        assert time.monotonic() < deadline, "the model was never asked"
        time.sleep(0.02)


def test_a_photo_sent_while_a_turn_runs_interrupts_it_and_reaches_the_model_as_a_picture(world) -> None:
    """Interrupt mode with a photo (`main` redirects only plain text, `gateway/run_busy.py:871`): the
    running turn stops, its cut answer is never sent, and the photo's turn asks the model with the
    picture as an image part and the caption as text."""
    standin, home, log = world([{"text": "slow answer", "delay": 4}, {"text": "a red dot"}],
                               config="agent:\n  image_input_mode: native\n")
    _connected(home)
    standin.user_says("first")
    _calls_reach(log, 1)
    photo = standin.user_says("what about this?", photo=PNG)
    standin.wait(lambda: any(m["text"] == "a red dot" for m in standin.sent()))
    time.sleep(4.5)
    sent = standin.sent()
    assert "slow answer" not in [m["text"] for m in sent]
    answer = next(m for m in sent if m["text"] == "a red dot")
    assert answer["reply_parameters"]["message_id"] == photo
    user = [m for m in _model_calls(log)[-1]["messages"] if m["role"] == "user"][-1]["content"]
    assert isinstance(user, list), user
    kinds = [part["type"] for part in user]
    assert user[kinds.index("image_url")]["image_url"]["url"].startswith("data:image/png")
    assert any(part["type"] == "text" and "what about this?" in part["text"] for part in user)


def test_a_text_sent_while_a_turn_runs_redirects_it_and_the_answer_quotes_it(world) -> None:
    """`main`'s interrupt mode for plain text: the running turn takes the new message as a correction
    ("↪ Redirected current run..."), and its answer replies to the new message (#115001)."""
    standin, home, log = world([{"text": "slow answer", "delay": 4}, {"text": "fresh answer"}])
    _connected(home)
    standin.user_says("first")
    _calls_reach(log, 1)
    second = standin.user_says("actually, this")
    standin.wait(lambda: any(m["text"] == "fresh answer" for m in standin.sent()))
    time.sleep(4.5)
    texts = [m["text"] for m in standin.sent()]
    assert "↪ Redirected current run. I&#x27;ll adjust using your correction." in texts or \
        "↪ Redirected current run. I'll adjust using your correction." in texts, texts
    assert "slow answer" not in texts
    answer = next(m for m in standin.sent() if m["text"] == "fresh answer")
    assert answer["reply_parameters"]["message_id"] == second
    assert len(_model_calls(log)) == 2


def test_a_topic_that_is_gone_is_answered_in_the_chat_itself(world) -> None:
    """`main` 41d9d08078: Telegram answering "message thread not found" (the topic was closed or deleted) sends the
    reply once more without the topic, so the user still gets it."""
    standin, home, _log = world([{"text": "still answered"}])
    _connected(home)
    standin.refuse("sendMessage", 400, "Bad Request: message thread not found")
    standin.user_says("anyone?", chat=-100333, chat_type="supergroup", thread=9, forum=True)
    standin.wait(lambda: len(standin.messages) >= 1)
    last = standin.sent()[-1]
    assert "message_thread_id" not in last and last["text"] == "still answered" and last["chat_id"] == "-100333"
