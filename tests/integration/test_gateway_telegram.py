"""Telegram through the real gateway process against a local stand-in for the Bot API
(`telegram_standin.py`), with `tests/e2e/fake_provider.py` as the model.

What a Telegram user sees: the answer arrives as an HTML-formatted reply to their message; an
update Telegram delivers again is answered once; a forum topic's answer goes to the topic; a 429
is waited out and the message still arrives once; a message Telegram cannot parse is resent as
plain text; a second gateway with the same bot token (another profile) leaves Telegram alone
instead of fighting over `getUpdates`; a rejected token keeps the platform down and says why.
"""
from __future__ import annotations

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
              token: str = TOKEN) -> tuple[StandIn, Path, Path]:
        home, log = tmp_path / name, tmp_path / f"{name}-requests.jsonl"
        home.mkdir()
        server = fake_provider.serve(steps, log)
        closers.append(lambda: (server.shutdown(), server.server_close()))
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"telegram:\n  base_url: {standin.url}\n")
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
    standin.refuse("sendMessage", 429, "Too Many Requests: retry after 1", retry_after=1)
    standin.user_says("topic question", chat=-100222, chat_type="supergroup", thread=7, forum=True)
    standin.wait(lambda: len(standin.sent()) >= 2)  # the refused one, then the one sent after the wait
    time.sleep(1.5)
    assert len(standin.messages) == 1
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
