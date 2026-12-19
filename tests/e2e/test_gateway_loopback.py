"""A chat through the real gateway, end to end: `hermes gateway run` with the loopback platform on a
local socket, `tests/e2e/fake_provider.py` as the model, a temp `HERMES_HOME`.

What a chat user observes: the model's answer comes back as a reply to their message; a message the
platform delivers twice is answered once (and the model asked once); while a turn runs, the busy
mode decides (interrupt: the running turn stops and the new message is answered; queue: both are
answered in order, and a burst sent while busy is one turn; steer: the new message reaches the
running turn after its tool call); `/stop` answers "Stopped" and the stopped turn says nothing after
it; `/new` starts a new conversation (and the legacy `sessions/sessions.json` mirror names it).
"""

import json
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from ruamel.yaml import YAML
from tests.e2e import fake_provider
from tests.integration.waiting import until

from hermes.core.home import Home
from hermes.gateway import commands

REPO = Path(__file__).resolve().parents[2]
HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("posix")


SEEN = "onboarding:\n  seen:\n    busy_input_prompt: true\n"   # main's one-time /busy tip already shown


class Chat:
    """The platform side of the loopback socket: sends messages, reads what the bot writes."""

    def __init__(self, port: int) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port))
        self.buffer = b""
        self.frames: list[dict[str, Any]] = []
        self.ids = iter(range(1, 10_000))

    def send(self, text: str, *, chat: str = "c1", message: str | None = None, **extra: Any) -> str:
        message = message or f"m{next(self.ids)}"
        frame = {"chat": chat, "user": "u1", "id": message, "text": text, **extra}
        self.sock.sendall(json.dumps(frame).encode() + b"\n")
        return message

    def _read(self, deadline: float) -> bool:
        """Read what arrives before *deadline* into `frames`; False when the socket closed."""
        self.sock.settimeout(max(0.01, deadline - time.monotonic()))
        try:
            data = self.sock.recv(65536)
        except TimeoutError:
            return True
        if not data:
            return False
        self.buffer += data
        *lines, self.buffer = self.buffer.split(b"\n")
        self.frames += [json.loads(line) for line in lines if line]
        return True

    def until(self, check: Callable[[dict[str, Any]], bool], timeout: float = 30) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            found = next((frame for frame in self.frames if check(frame)), None)
            if found is not None:
                return found
            if time.monotonic() >= deadline or not self._read(deadline):
                raise AssertionError(f"not seen; frames: {[f for f in self.frames if f['op'] != 'typing']}")

    def said(self) -> list[str]:
        return [f["text"] for f in self.frames if f["op"] == "send"]

    def drain(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and self._read(deadline):
            pass


@dataclass
class Gateway:
    start: Callable[[list[dict[str, Any]], str, dict[str, str]], tuple[Chat, Path]]
    procs: list[subprocess.Popen[bytes]]
    relaunch: Callable[[], Chat]

    def __call__(self, steps: list[dict[str, Any]], config: str = "",
                 environ: dict[str, str] | None = None) -> tuple[Chat, Path]:
        return self.start(steps, config, environ or {})


@pytest.fixture
def gateway(tmp_path: Path) -> Iterator[Gateway]:
    procs: list[subprocess.Popen[bytes]] = []
    servers: list[Any] = []

    extra: dict[str, str] = {}

    def start(steps: list[dict[str, Any]], config: str, environ: dict[str, str]) -> tuple[Chat, Path]:
        extra.update(environ)
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        home.mkdir(exist_ok=True)   # a test may lay files in it first (a plugin `main` installed)
        server = fake_provider.serve(steps, log)
        servers.append(server)
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"loopback:\n  port: 0\n  home_channel: home\n{config}")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake\nLOOPBACK_ALLOW_ALL_USERS=true\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC", **extra}
        procs.append(subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL))
        record = home / "gateway" / "loopback.json"
        until(lambda: record.exists() or procs[-1].poll() is not None, why="the gateway did not start")
        assert record.exists(), "the gateway did not start"
        time.sleep(0.05)
        return Chat(json.loads(record.read_text())["port"]), log

    def relaunch() -> Chat:
        """A new process on the same home (the first exited), as a service manager restarts it."""
        home = tmp_path / "home"
        record = home / "gateway" / "loopback.json"
        record.unlink(missing_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC", **extra}
        procs.append(subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL))
        until(lambda: record.exists() or procs[-1].poll() is not None, why="the gateway did not start again")
        assert record.exists(), "the gateway did not start again"
        time.sleep(0.05)
        return Chat(json.loads(record.read_text())["port"])

    yield Gateway(start, procs, relaunch)
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=20)
    for server in servers:
        server.shutdown()
        server.server_close()


def model_calls(log: Path) -> list[dict[str, Any]]:
    return [item["body"] for item in fake_provider.requests(log) if item["body"].get("tools")]


def test_polling_during_a_request_sees_only_complete_calls(tmp_path: Path) -> None:
    log = tmp_path / "requests.jsonl"
    call = {"tools": ["example"], "content": "☤"}
    line = json.dumps({"body": call}, ensure_ascii=False).encode() + b"\n"
    for end in range(len(line)):
        log.write_bytes(line + line[:end])
        assert model_calls(log) == [call]
    log.write_bytes(line + b"invalid\n")
    with pytest.raises(json.JSONDecodeError):
        model_calls(log)


def last_user(body: dict[str, Any]) -> str:
    users = [m for m in body["messages"] if m["role"] == "user"]
    content = users[-1]["content"]
    return fake_provider.words(content if isinstance(content, str) else "".join(p.get("text", "") for p in content))


def test_an_answer_comes_back_once_even_when_the_platform_redelivers(gateway) -> None:
    # queued without an ack: "again" may land while the first turn is still storing its answer (a loaded
    # machine), which is not what this test is about
    chat, log = gateway([{"text": "hello from the model"}, {"text": "second"}],
                        "display:\n  busy_input_mode: queue\n  busy_ack_enabled: false\n")
    first = chat.send("hi")
    reply = chat.until(lambda f: f["op"] == "send")
    assert reply["text"] == "hello from the model" and reply["reply_to"] == first
    chat.send("hi", message=first)
    chat.send("again")
    assert chat.until(lambda f: f["op"] == "send" and f["text"] == "second")
    assert chat.said() == ["hello from the model", "second"]
    assert len(model_calls(log)) == 2


def test_interrupt_mode_redirects_the_running_turn_to_the_new_message(gateway) -> None:
    """`main`'s interrupt mode while the model is answering: the request in flight is cut and the same
    turn asks again with the new message as the user's correction (`Session.redirect`), acknowledged
    with "↪ Redirected current run"; the cut answer is never sent."""
    chat, log = gateway([{"text": "slow answer", "delay": 4}, {"text": "fresh answer"}], SEEN)
    chat.send("first")
    until(lambda: len(model_calls(log)) >= 1, timeout=20, why="the model was never called")
    chat.send("actually, this")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "fresh answer")
    chat.drain(4.5)
    said = chat.said()
    assert "↪ Redirected current run. I'll adjust using your correction." in said
    assert "slow answer" not in said
    calls = model_calls(log)
    users = [fake_provider.words(m["content"]) for m in calls[-1]["messages"] if m["role"] == "user"]
    assert len(calls) == 2 and users[0] == "first" and users[-1].endswith("\n\nactually, this")


def test_queue_mode_answers_both_in_order(gateway) -> None:
    chat, _log = gateway([{"text": "one", "delay": 1.5}, {"text": "two"}], "display:\n  busy_input_mode: queue\n")
    chat.send("first")
    time.sleep(0.4)
    chat.send("second")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "two")
    assert chat.said() == ["one", "two"]


def test_queue_mode_merges_a_burst_sent_while_busy_into_one_turn(gateway) -> None:
    """`main`'s busy debounce: messages sent within 0.35 s of each other while a turn runs are
    one next turn, joined by newlines, and nothing acknowledges them."""
    chat, log = gateway([{"text": "one", "delay": 1.5}, {"text": "two"}], "display:\n  busy_input_mode: queue\n")
    chat.send("first")
    until(lambda: len(model_calls(log)) >= 1, timeout=20, why="the model was never called")
    chat.send("second")
    chat.send("third")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "two")
    assert chat.said() == ["one", "two"]
    assert len(model_calls(log)) == 2 and last_user(model_calls(log)[1]) == "second\nthird"


def test_steer_reaches_the_running_turn_after_its_tool_call(gateway) -> None:
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 2; echo done"}}]},
             {"text": "steered answer"}]
    chat, log = gateway(steps, "display:\n  busy_input_mode: steer\n" + SEEN)
    chat.send("run the thing")
    until(lambda: len(model_calls(log)) >= 1, timeout=20, why="the model was never called")
    time.sleep(0.3)
    chat.send("also check the logs")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "steered answer")
    assert "⏩ Steered into current run. Your message arrives after the next tool call." in chat.said()
    assert "also check the logs" in json.dumps(model_calls(log)[1]["messages"])
    assert len(model_calls(log)) == 2


def test_localized_commands_confirm_the_same_actions_and_keep_their_wire_ids(gateway: Gateway) -> None:
    from hermes.core.i18n import Strings

    german = Strings("de")
    chat, log = gateway([], "display:\n  language: de\n")

    def send(command: str) -> dict[str, Any]:
        chat.frames.clear()
        chat.send(command)
        return chat.until(lambda frame: frame["op"] == "send")

    status = send("/status")["text"]
    assert status.startswith("📊 **Hermes-Gateway-Status**\n")
    assert german("gateway.status.model_provider", model="fake-model", provider="custom") in status
    assert german("gateway.status.agent_running", state=german("gateway.status.state_no")) in status
    assert send("/busy queue")["text"] == german(
        "gateway.busy.set", mode="queue", behavior=german("gateway.busy.behavior_queue_long"))
    assert send("/busy")["text"] == german(
        "gateway.busy.status", mode="queue", behavior=german("gateway.busy.behavior_queue_short"))
    assert send("/steer")["text"] == german("gateway.steer.usage_idle")
    assert send("/deny")["text"] == german("gateway.deny.no_pending")
    card = send("/new")
    assert card["text"] == german("gateway.confirm.destructive_prompt", command="new",
                                  detail=german("gateway.confirm.detail_new"), prefix="/")
    buttons = [item for row in card["buttons"] for item in row]
    assert [label for label, _ in buttons] == ["✅ Einmalig genehmigen", "🔒 Immer genehmigen", "❌ Abbrechen"]
    assert [data.split(":")[1] for _, data in buttons] == ["once", "always", "cancel"]
    assert send("/cancel")["text"] == german("gateway.confirm.cancelled", command="new")
    send("/new")
    reply = send("/approve")["text"]
    assert german("gateway.session.info_model", model="fake-model") in reply
    assert "\n✦ Tipp: " in reply
    assert not model_calls(log)


def test_stop_then_new(gateway, tmp_path: Path) -> None:
    chat, log = gateway([{"text": "never shown", "delay": 3}, {"text": "after new"}])
    chat.send("long task")
    until(lambda: len(model_calls(log)) >= 1, timeout=20, why="the model was never called")
    chat.send("/stop")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "⚡ Stopped. You can continue this session.")
    chat.send("/new")   # idle: `main` asks first (approvals.destructive_slash_confirm), with buttons
    card = chat.until(lambda f: f["op"] == "send" and f["text"].startswith("⚠️ **Confirm /new**"))
    assert [[label for label, _data in row] for row in card["buttons"]] == [
        ["✅ Approve Once", "🔒 Always Approve"], ["❌ Cancel"]]
    chat.send(card["buttons"][0][0][1])   # the platform hands a pressed button's data back as text
    chat.until(lambda f: f["op"] == "send" and f["text"].startswith(
        "✨ Session reset! Starting fresh.\n\n◆ Model: `fake-model`\n◆ Provider: custom\n✦ Tip: "))
    chat.send("hello again")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "after new")
    chat.drain(3.5)
    assert "never shown" not in chat.said()
    with sqlite3.connect(tmp_path / "home" / "state.db") as db:
        rows = db.execute("SELECT session_key, end_reason FROM sessions ORDER BY started_at").fetchall()
    assert rows == [("agent:main:loopback:dm:c1", "session_reset"), ("agent:main:loopback:dm:c1", None)]
    with sqlite3.connect(tmp_path / "home" / "state.db") as db:
        current = db.execute("SELECT id FROM sessions WHERE ended_at IS NULL").fetchone()[0]
    mirror_file = tmp_path / "home" / "sessions" / "sessions.json"
    mirror = json.loads(mirror_file.read_text())   # main's legacy mirror, still written by default
    assert list(mirror) == ["_README", "agent:main:loopback:dm:c1"]
    assert mirror["agent:main:loopback:dm:c1"]["session_id"] == current
    assert mirror_file.stat().st_mode & 0o777 == 0o600


HELD_TWO = ("⚡ Stopped. You can continue this session.\n2 messages are on hold: /queue runs them in order, "
            "/queue clear drops them. A new message goes first.")


def _answered(chat: Chat, message: str) -> dict[str, Any]:
    return chat.until(lambda f: f["op"] == "send" and f.get("reply_to") == message)


def _two_held(gateway: Gateway, steps: list[dict[str, Any]]) -> tuple[Chat, Path]:
    """A running turn, two messages `/queue`d behind it, then `/stop`: both are held."""
    chat, log = gateway([{"text": "never shown", "delay": 3}, *steps])
    chat.send("long task")
    until(lambda: len(model_calls(log)) >= 1, timeout=20, why="the model was never called")
    for text in ("first later", "second later"):
        assert _answered(chat, chat.send(f"/queue {text}"))["text"] == "Queued for the next turn."
    assert _answered(chat, chat.send("/stop"))["text"] == HELD_TWO
    return chat, log


def test_stop_holds_the_queue_until_queue_runs_it(gateway) -> None:
    """The operator's item 33: after `/stop` nothing the chat queued runs by itself (`main`'s gateway cancelled
    it silently, e69cda137a; the rewrite used to run it at once). A new message goes first; `/queue <text>`
    joins the held ones; bare `/queue` runs them, oldest first, each as its own turn."""
    chat, log = _two_held(gateway, [{"text": "fresh answer"}, {"text": "a1"}, {"text": "a2"}, {"text": "a3"}])
    assert _answered(chat, chat.send("/queue third later"))["text"] == (
        "Queued behind the messages on hold: /queue runs them in order.")
    chat.send("new question")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "fresh answer")
    calls = model_calls(log)
    assert len(calls) == 2 and last_user(calls[1]).endswith("new question")   # (after the stopped message)
    assert _answered(chat, chat.send("/queue"))["text"] == "Running 3 messages on hold, oldest first."
    chat.until(lambda f: f["op"] == "send" and f["text"] == "a3")
    assert [last_user(body) for body in model_calls(log)[2:]] == ["first later", "second later", "third later"]
    assert "never shown" not in chat.said()


def test_queue_clear_drops_what_a_stop_held(gateway) -> None:
    chat, log = _two_held(gateway, [{"text": "must not run"}])
    assert _answered(chat, chat.send("/queue clear"))["text"] == "Cleared 2 queued prompts."
    assert _answered(chat, chat.send("/queue"))["text"] == "Usage: /queue <prompt>"
    assert _answered(chat, chat.send("/queue clear"))["text"] == "Queue is empty."
    assert len(model_calls(log)) == 1


def test_a_restart_keeps_what_a_stop_held(gateway) -> None:
    """The hold is stored: the next process holds the same messages, and `/queue` runs them there."""
    _chat, log = _two_held(gateway, [{"text": "a1"}, {"text": "a2"}])
    first = gateway.procs[-1]
    first.terminate()
    first.wait(timeout=30)
    back = gateway.relaunch()
    assert _answered(back, back.send("/queue", message="after-restart"))["text"] == (
        "Running 2 messages on hold, oldest first.")
    back.until(lambda f: f["op"] == "send" and f["text"] == "a2")
    first_held, second_held = (last_user(body) for body in model_calls(log)[1:])
    assert first_held.endswith("first later") and second_held == "second later"   # (after the stopped message)


LOST = ("⚠️ Your message “slow one” was interrupted when Hermes stopped. Reply /retry to run it again.\n"
        "1 message is on hold: /queue runs it, /queue clear drops it. A new message goes first.")


def test_a_turn_lost_with_the_gateway_is_said_and_what_was_queued_behind_it_waits(gateway) -> None:
    """Harness 34: the gateway dies mid-turn. The next process tells the chat once that its message was
    interrupted, and nothing runs again by itself (what the lost turn did is unknown; `main` pauses the chat's
    queue behind it): `/retry` runs the message again, and what was queued behind it waits, held, for `/queue`."""
    chat, log = gateway([{"text": "never shown", "delay": 60}, {"text": "retried answer"},
                         {"text": "follower answer"}])
    chat.send("slow one")
    until(lambda: len(model_calls(log)) >= 1, timeout=20, why="the model was never called")
    assert _answered(chat, chat.send("/queue follower"))["text"] == "Queued for the next turn."
    first = gateway.procs[-1]
    first.kill()
    first.wait(timeout=30)
    back = gateway.relaunch()
    assert back.until(lambda f: f["op"] == "send" and f["text"].startswith("⚠️"))["text"] == LOST
    assert _answered(back, back.send("/retry", message="retry"))["text"] == "retried answer"
    assert "slow one" in last_user(model_calls(log)[1])
    assert _answered(back, back.send("/queue", message="release"))["text"] == "Running the message on hold."
    back.until(lambda f: f["op"] == "send" and f["text"] == "follower answer")
    assert [last_user(body) for body in model_calls(log)[2:]] == ["follower"]
    assert "never shown" not in chat.said() + back.said()


def test_a_steer_left_over_at_stop_is_held_and_announced(gateway) -> None:
    """A steer the stopped turn never took is held like a queued message (main #159085: it must not start a turn
    by itself) and the /stop reply counts it."""
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 3; echo done"}}]},
             {"text": "steer answered"}]
    chat, log = gateway(steps, "display:\n  busy_input_mode: steer\n" + SEEN)
    chat.send("run the thing")
    until(lambda: len(model_calls(log)) >= 1, timeout=20, why="the model was never called")
    chat.send("also check the logs")
    chat.until(lambda f: f["op"] == "send" and f["text"].startswith("⏩ Steered"))
    assert _answered(chat, chat.send("/stop"))["text"] == (
        "⚡ Stopped. You can continue this session.\n1 message is on hold: /queue runs it, /queue clear drops it. "
        "A new message goes first.")
    assert _answered(chat, chat.send("/queue"))["text"] == "Running the message on hold."
    chat.until(lambda f: f["op"] == "send" and f["text"] == "steer answered")
    assert last_user(model_calls(log)[-1]).endswith("also check the logs")


def test_stop_ends_the_background_processes_this_chat_started(gateway, tmp_path: Path) -> None:
    """`main`'s chat `/stop` (gateway/stop_processes.py) also ends the background processes the chat's
    conversation started and says how many, even with no turn running."""
    marker = tmp_path / "alive"
    command = f"while true; do touch {marker}; sleep 0.2; done"
    chat, _log = gateway([{"tool_calls": [{"name": "terminal", "arguments": {"command": command, "background": True}}]},
                         {"text": "started it"}])
    chat.send("start a watcher")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "started it")
    until(marker.exists, timeout=20, why="the background process never ran")
    reply = _answered(chat, chat.send("/stop"))
    assert reply["text"] == ("⚡ Stopped. You can continue this session.\n"
                             "Also stopped 1 background process(es) this chat started.")
    marker.unlink()
    chat.drain(1.0)   # the loop touched it every 0.2 s while it ran
    assert not marker.exists()
    assert _answered(chat, chat.send("/stop"))["text"] == "No active task to stop."


def _route_yolo(home: Path, toggle: bool) -> None:
    """Write a chat's `/yolo` on its route as `main` stores it (gateway/session.py `SessionEntry.to_dict`)."""
    with sqlite3.connect(home / "state.db") as db:
        changed = db.execute("UPDATE gateway_routing SET entry_json = json_set(entry_json, '$.yolo', json(?),"
                             " '$.yolo_toggle', json(?))", ("true" if toggle else "false",) * 2).rowcount
    assert changed == 1


def test_a_chats_yolo_on_its_route_holds_across_restarts_off_included(gateway, tmp_path: Path) -> None:
    """`main` keeps a chat's `/yolo` on its routing entry (`yolo_toggle`) and restores it before every turn
    (`restore_gateway_yolo`, off included): a home that had the bypass on in `main` runs a flagged command without
    asking after the upgrade; turned off, the same command is asked about again."""
    doomed = tmp_path / "doomed"
    remove = {"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {doomed}"}}]}
    chat, _log = gateway([{"text": "hello"}, remove, {"text": "removed"}, remove, {"text": "asked"}],
                         "approvals:\n  mode: manual\n  timeout: 5\n")
    chat.send("hi")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "hello")
    home = tmp_path / "home"
    for proc in gateway.procs:
        proc.terminate()
        proc.wait(timeout=20)

    doomed.mkdir()
    _route_yolo(home, True)
    chat = gateway.relaunch()
    chat.send("remove it", message="after-first-restart")   # a new connection numbers from m1 again
    chat.until(lambda f: f["op"] == "send" and f["text"] == "removed")
    assert not doomed.exists()
    assert not [f for f in chat.frames if f["op"] == "send" and f.get("buttons")]
    gateway.procs[-1].terminate()
    gateway.procs[-1].wait(timeout=20)

    doomed.mkdir()
    _route_yolo(home, False)
    chat = gateway.relaunch()
    chat.send("remove it again", message="after-second-restart")
    card = chat.until(lambda f: f["op"] == "send" and bool(f.get("buttons")))
    assert any(data.startswith("ea:once:") for row in card["buttons"] for _label, data in row)
    chat.send("/deny")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "asked")
    assert doomed.exists()


def test_tool_progress_lines_then_the_answer(gateway) -> None:
    """A platform of `main`'s high display tier shows each tool call as a progress line (one
    message, edited as calls accumulate), the terminal command as a code block, before the answer."""
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
             {"tool_calls": [{"name": "read_file", "arguments": {"path": "notes.txt"}}]},
             {"text": "all done"}]
    chat, _log = gateway(steps)
    chat.send("do it")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "all done")
    chat.drain(2.0)
    progress = [f for f in chat.frames if f["op"] in ("send", "edit") and f["text"].startswith("💻")]
    assert progress[0]["text"] == "💻 terminal\n```\necho hi\n```"
    assert progress[-1]["text"] == "💻 terminal\n```\necho hi\n```\n📖 Reading notes.txt"
    assert len({f["message_id"] for f in progress}) == 1
    assert chat.said()[-1] == "all done"


def test_a_saved_display_change_applies_to_the_next_message(gateway, tmp_path: Path) -> None:
    """`main` reads the display settings per message: what a chat's `/verbose` saves
    (`display.platforms.<platform>.tool_progress`) shows on the next turn, no restart."""
    call = {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}
    chat, _log = gateway([call, {"text": "first"}, call, {"text": "second"}], "display:\n  tool_progress: 'off'\n")
    chat.send("one")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "first")
    assert not [f for f in chat.frames if f["op"] in ("send", "edit") and f["text"].startswith("💻")]
    config, yaml = tmp_path / "home" / "config.yaml", YAML()
    tree = yaml.load(config.read_text())
    tree["display"]["platforms"] = {"loopback": {"tool_progress": "all"}}
    with config.open("w") as out:
        yaml.dump(tree, out)
    chat.send("two")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "second")
    progress = [f for f in chat.frames if f["op"] in ("send", "edit") and f["text"].startswith("💻")]
    assert progress and progress[0]["text"] == "💻 terminal\n```\necho hi\n```"


DELEGATION = """\
plugins:
  enabled: [advanced-delegation]
delegation:
  model: helper-model
  backends:
    model_map:
      options:
        - {name: fast, description: Cheap and quick., provider: openrouter, model: google/gemini-3-flash-preview}
      default: fast
"""


def _delegation(gateway: Gateway, tmp_path: Path, steps: list[dict[str, Any]] | None = None) -> Chat:
    """A chat on a home with the shipped advanced-delegation port, whose `/delegation` asks (`ask_choice`)."""
    previous = tmp_path / "home" / "plugins" / "advanced-delegation"   # what `main` installed
    previous.mkdir(parents=True)
    (previous / "plugin.yaml").write_text("name: advanced-delegation\nversion: 1.2.1\nkind: standalone\n")
    chat, _log = gateway(steps or [], DELEGATION)
    return chat


def _said_next(chat: Chat, text: str) -> str:
    seen = len(chat.said())
    chat.send(text)
    chat.until(lambda _f: len(chat.said()) > seen)
    return chat.said()[seen]


def test_a_command_that_asks_is_asked_in_the_chat_and_runs_with_the_answers(gateway, tmp_path: Path) -> None:
    """`main` asks a plugin command's choice in a chat as a clarify question (gateway/plugin_command_choice.py:
    the numbered list answered by a typed reply) and the command goes on with the answer; one question at a time."""
    chat = _delegation(gateway, tmp_path)
    first = _said_next(chat, "/delegation")
    assert first.startswith("❓ Delegation mode: Default. Switch to:\n  1. Default (current)")
    assert "\n  2. Model routes" in first
    assert "Reply with the number, the option text, or your own answer." in first
    seen = len(chat.said())
    chat.send("7")   # an out-of-range number: no answer, the question waits for another try (nothing said)
    chat.send("2")
    chat.until(lambda _f: len(chat.said()) > seen)
    assert chat.said()[seen].startswith("❓ Use Model routes from:\n  1. ")
    done = _said_next(chat, "1")
    assert done.startswith("Delegation mode: Model routes, saved. It takes effect from the next session")
    saved = YAML(typ="safe").load((tmp_path / "home" / "config.yaml").read_text())
    assert saved["delegation"]["backend"] == "model_map"


def test_skip_cancels_a_commands_question_with_its_own_words(gateway, tmp_path: Path) -> None:
    chat = _delegation(gateway, tmp_path)
    assert _said_next(chat, "/delegation").startswith("❓ Delegation mode: Default. Switch to:")
    assert _said_next(chat, "skip").startswith("Delegation mode: Default\n  1. Default")   # its typed listing
    assert "backend" not in YAML(typ="safe").load((tmp_path / "home" / "config.yaml").read_text())["delegation"]


def test_words_leave_a_commands_question_and_a_command_leaves_it_waiting(gateway, tmp_path: Path) -> None:
    """Words that pick nothing are the user moving on, as `main` reads them (its clarify intercept withdraws the
    question, `ask_choice` returns None and the command falls back to its typed listing): the words go on as a
    message. A command is no answer and leaves the question waiting (`main` run_inbound `_hm_clarify_reply`)."""
    chat = _delegation(gateway, tmp_path, [{"text": "noted"}])
    assert _said_next(chat, "/delegation").startswith("❓ Delegation mode: Default. Switch to:")
    seen = len(chat.said())
    chat.send("what is delegation for?")
    chat.until(lambda _f: len(chat.said()) >= seen + 2)
    assert chat.said()[seen].startswith("Delegation mode: Default\n  1. Default")
    assert chat.said()[seen + 1] == "noted"
    assert _said_next(chat, "/delegation").startswith("❓ Delegation mode: Default. Switch to:")
    assert not _said_next(chat, "/status").startswith("❓")   # one message
    assert _said_next(chat, "2").startswith("❓ Use Model routes from:\n  1. ")


def test_the_runtime_footer_goes_under_the_final_reply(gateway) -> None:
    """`display.runtime_footer` (off by default) puts `main`'s footer under the turn's final reply, in the same
    message (gateway/runtime_footer.py): the platform's own section over the global one, the model without its
    vendor, the context occupancy; a reply with tool calls before it carries none."""
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "true"}}], "text": "looking"},
             {"text": "done"}, {"text": "again"}]
    config = ("display:\n  interim_assistant_messages: true\n  runtime_footer:\n    enabled: true\n"
              "  platforms:\n    loopback:\n      runtime_footer:\n        fields: [model, context_pct, nothing]\n")
    chat, _log = gateway(steps, config)
    chat.send("go")
    final = chat.until(lambda f: f["op"] == "send" and f["text"].startswith("done"))
    assert re.fullmatch(r"done\n\nfake-model · \d+%", final["text"]), final["text"]
    assert [f["text"] for f in chat.frames if f["op"] == "send" and f["text"].startswith("looking")] == ["looking"]
    chat.send("more")
    again = chat.until(lambda f: f["op"] == "send" and f["text"].startswith("again"))
    assert re.fullmatch(r"again\n\nfake-model · \d+%", again["text"]), again["text"]


def test_a_known_bot_gets_the_models_reply_and_nothing_else(gateway) -> None:
    """A bot peer reads each message as a new turn (`main` bot_peer_notices, #137027): a busy ack, progress lines
    and the footer sent to it would start turns there whose replies start turns here. A command it sends is
    answered (main's command handlers have no such rule). A person in the same chat still gets all of it."""
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 2"}}]}, {"text": "for the bot"},
             {"text": "for the person"}]
    chat, log = gateway(steps, "display:\n  busy_input_mode: steer\n  tool_progress: all\n  runtime_footer:\n"
                               "    enabled: true\n    fields: [model]\n" + SEEN)
    assert _said_next(chat, "/status").startswith("📊 **Hermes")   # a person's command, before
    seen = len(chat.said())
    chat.send("go", bot=True, user="peer-bot")
    until(lambda: len(model_calls(log)) >= 1, timeout=20, why="the model was never called")
    chat.send("also this", bot=True, user="peer-bot")   # steered into its running turn: no "Steered" ack
    chat.until(lambda f: f["op"] == "send" and f["text"] == "for the bot")
    assert chat.said()[seen:] == ["for the bot"]
    assert _said_next(chat, "/status").startswith("📊 **Hermes")   # nothing of the bot's turn sticks
    chat.send("and you?")
    chat.until(lambda f: f["op"] == "send" and f["text"].startswith("for the person"))
    assert chat.said()[-1] == "for the person\n\nfake-model"


def test_typing_indicator_off_sends_no_typing(gateway) -> None:
    """`typing_indicator: false` stops every typing action (intended difference: `main` still sent
    them from its progress and follow-up paths)."""
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 2.5"}}]}, {"text": "done"}]
    chat, _log = gateway(steps, "  typing_indicator: false\n")
    chat.send("go")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "done")
    assert not [f for f in chat.frames if f["op"] == "typing"]


def test_files_and_replies_reach_the_model_in_mains_words(gateway, tmp_path: Path) -> None:
    """A document is saved to the media cache and named to the model; a voice note with no
    speech-to-text says where the audio is; a reply quotes the message it answers."""
    import base64

    chat, log = gateway([{"text": "read it"}, {"text": "heard"}])
    doc = {"kind": "document", "name": "notes.txt", "mime": "text/plain",
           "data": base64.b64encode(b"line one").decode()}
    chat.send("what is in this?", files=[doc], reply_to="7", reply_text="earlier words")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "read it")
    text = last_user(model_calls(log)[0])
    saved = sorted((tmp_path / "home" / "cache" / "documents").iterdir())
    assert len(saved) == 1 and saved[0].name.startswith("doc_") and saved[0].name.endswith("_notes.txt")
    assert saved[0].read_bytes() == b"line one" and saved[0].stat().st_mode & 0o777 == 0o600
    assert text == ('[Replying to: "earlier words"]\n\n'
                    f"[The user sent a text document: 'notes.txt'. It is saved at: {saved[0]}. Its content is not "
                    "inlined here. Read the cached file yourself before answering when the user's request involves "
                    "its contents.]\n\nwhat is in this?")
    voice = {"kind": "voice", "mime": "audio/ogg", "data": base64.b64encode(b"OggS....").decode(), "duration": 3}
    chat.send("", files=[voice])
    chat.until(lambda f: f["op"] == "send" and f["text"] == "heard")
    audio = next((tmp_path / "home" / "cache" / "audio").iterdir())
    assert last_user(model_calls(log)[1]) == (
        f"[voice message could not be transcribed automatically; the audio is available at: {audio}]")


def test_a_chat_photo_reaches_the_model_as_a_picture(gateway, tmp_path: Path) -> None:
    """A photo a chat user sends is staged as the turn's attachment and reaches a vision route as an
    image part of the user's message (`Session.run_turn(images=)`), the caption as its text."""
    import base64

    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJ"
                           "RU5ErkJggg==")
    chat, log = gateway([{"text": "a red dot"}], "agent:\n  image_input_mode: native\n")
    photo = {"kind": "image", "name": "dot.png", "mime": "image/png", "data": base64.b64encode(png).decode()}
    chat.send("what is this?", files=[photo])
    chat.until(lambda f: f["op"] == "send" and f["text"] == "a red dot")
    user = [m for m in model_calls(log)[0]["messages"] if m["role"] == "user"][-1]["content"]
    assert isinstance(user, list), user
    kinds = [part["type"] for part in user]
    assert "image_url" in kinds and user[kinds.index("image_url")]["image_url"]["url"].startswith("data:image/png")
    assert any(part["type"] == "text" and "what is this?" in part["text"] for part in user)


def test_media_directives_send_files_and_a_long_reply_is_attached(gateway, tmp_path: Path) -> None:
    """`MEDIA:<path>` in a reply sends the file as its kind and leaves the line out of the text; a
    reply needing more messages than the platform allows is sent as `reply-<hex>.md` with `main`'s
    caption."""
    picture = tmp_path / "chart.png"
    picture.write_bytes(b"\x89PNG\r\n\x1a\n")
    long_text = "\n".join(f"line {i} " + "x" * 40 for i in range(40))
    chat, _log = gateway([{"text": f"Here it is:\nMEDIA:{picture}"}, {"text": long_text}],
                         "  max_len: 100\n")
    chat.send("draw")
    sent = chat.until(lambda f: f["op"] == "send" and "file" in f)
    assert sent["file"] == {"path": str(picture), "kind": "image", "caption": None}
    assert "Here it is:" in chat.said()
    chat.send("long please")
    attached = chat.until(lambda f: f["op"] == "send" and f.get("file", {}).get("kind") == "document")
    assert attached["file"]["caption"] == "📎 Long reply: the full text is attached."
    assert Path(attached["file"]["path"]).read_text() == long_text


def test_media_policy_withholds_credentials_and_delivers_an_operator_folder(gateway, tmp_path: Path) -> None:
    export = tmp_path / "export"
    export.mkdir()
    chart = export / "chart.png"
    chart.write_bytes(b"image")
    private = tmp_path / "home" / ".env"
    ordinary = tmp_path / "private.txt"
    ordinary.write_text("not shared")
    message = f"Requested chart\nMEDIA:{private}\nMEDIA:{ordinary}\nMEDIA:{chart}"
    config = f"gateway:\n  strict: true\n  trust_recent_files: false\n  media_delivery_allow_dirs: ['{export}']\n"
    chat, _log = gateway([{"text": message}], config)
    chat.send("draw")
    sent = chat.until(lambda f: f["op"] == "send" and "file" in f)
    assert sent["file"] == {"path": str(chart), "kind": "image", "caption": None}
    chat.drain(0.1)
    assert len([frame for frame in chat.frames if "file" in frame]) == 1


def test_home_channel_nudge_sethome_and_busy(gateway, tmp_path: Path) -> None:
    """With no home channel, a new conversation's first turn starts with `main`'s nudge; `/sethome`
    saves this chat as the home (config.yaml and `.env`) and the nudge stops; `/busy` reports and
    saves the busy input mode."""
    chat, _log = gateway([{"text": "one"}, {"text": "two"}], "display:\n  busy_input_mode: interrupt\n")
    config = tmp_path / "home" / "config.yaml"
    config.write_text(config.read_text().replace("  home_channel: home\n", ""))
    # the gateway read its config at boot; a fresh process sees the change
    chat.send("/busy")
    chat.until(lambda f: f["op"] == "send" and f["text"].startswith("**Busy input mode: `interrupt`"))
    chat.send("/busy queue")
    chat.until(lambda f: f["op"] == "send" and f["text"] == ("Busy input mode set to **`queue`** (saved).\n"
                                                            "_Messages will be queued for the next turn while Hermes "
                                                            "is busy._"))
    assert "busy_input_mode: queue" in config.read_text()
    chat.send("/sethome")
    chat.until(lambda f: f["op"] == "send" and f["text"] == (
        "✅ Home channel set to **c1** (ID: c1).\nCron jobs and cross-platform messages will be delivered here."))
    assert "LOOPBACK_HOME_CHANNEL=c1" in (tmp_path / "home" / ".env").read_text()
    assert "chat_id: c1" in config.read_text()


def test_restart_from_the_chat_says_so_when_back(gateway, tmp_path: Path) -> None:
    """`/restart` exits 75 (a service manager restarts it); the next process tells the chat that
    asked, in `main`'s words, and the conversation continues."""
    chat, _log = gateway([{"text": "ok"}, {"text": "still here"}], environ={"HERMES_SUPERVISED_CHILD": "1"})
    chat.send("hello")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "ok")
    chat.send("/restart")
    chat.until(lambda f: f["op"] == "send" and f["text"].startswith("♻ Restarting gateway."))
    marker = tmp_path / "home" / ".restart_pending.json"
    deadline = time.monotonic() + 20
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert json.loads(marker.read_text())["requester"]["chat_id"] == "c1"
    first = gateway.procs[-1]
    assert first.wait(timeout=30) == 75
    back = gateway.relaunch()   # what systemd's Restart= does
    back.until(lambda f: f["op"] == "send" and f["text"] == "♻ Gateway restarted successfully. Your session continues.")
    back.send("are you there?", message="after-restart")   # a new platform message id
    back.until(lambda f: f["op"] == "send" and f["text"] == "still here")
    with sqlite3.connect(tmp_path / "home" / "state.db") as db:
        assert db.execute("SELECT COUNT(*) FROM sessions WHERE source = 'loopback'").fetchone() == (1,)


BACK = "♻ Gateway restarted successfully. Your session continues."


def test_restart_without_a_service_manager_starts_the_next_gateway_itself(gateway, tmp_path: Path) -> None:
    """With no service manager to restart it, `/restart` starts its successor itself once it has stopped
    (`main`'s detached restart helper); the chat hears it is back and the conversation continues."""
    chat, _log = gateway([{"text": "ok"}, {"text": "still here"}])
    chat.send("hello")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "ok")
    chat.send("/restart")
    chat.until(lambda f: f["op"] == "send" and f["text"].startswith("♻ Restarting gateway."))
    first = gateway.procs[-1]
    assert first.wait(timeout=30) == 75
    home, record = Home.at(tmp_path / "home"), tmp_path / "home" / "gateway" / "loopback.json"
    try:
        until(lambda: record.exists(), timeout=60, why="no gateway started after the restart")
        owner = commands.running(home)
        assert owner is not None and owner.pid != first.pid
        back = Chat(json.loads(record.read_text())["port"])
        back.until(lambda f: f["op"] == "send" and f["text"] == BACK)
        back.send("are you there?", message="after-restart")
        back.until(lambda f: f["op"] == "send" and f["text"] == "still here")
    finally:
        if (owner := commands.running(home)) is not None:
            os.kill(owner.pid, signal.SIGTERM)
            until(lambda: commands.running(home) is None, timeout=60, why="the successor did not stop")


def test_help_is_mains_command_list_from_the_shared_registry(gateway) -> None:
    """`/help` and `/help <page>` answer from the slash registry every surface shares, in `main`'s
    words: `contracts/gateway/help*.txt` were captured from `main` with its bundled skills synced, as
    its gateway does at start (`contracts/gateway/capture.py`). A page past the end shows the last."""
    chat, _log = gateway([], "  max_len: 100000\n")  # one message, not split into parts
    golden = REPO / "contracts" / "gateway"
    for typed, name in (("/help", "help"), ("/help 2", "help-2"), ("/help 9", "help-9")):
        expected = (golden / f"{name}.txt").read_text(encoding="utf-8").rstrip("\n")
        first = expected.splitlines()[0]
        before = len(chat.said())
        chat.send(typed)
        chat.until(lambda f, first=first: f["op"] == "send" and f["text"].startswith(first))
        chat.drain(0.5)
        assert "\n".join(chat.said()[before:]) == expected


def test_what_the_background_review_saved_is_said_in_the_chat_after_the_answer(gateway, tmp_path: Path) -> None:
    """`main` shows the background review's "💾 Self-improvement review: ..." line in the chat after
    the turn's reply (`gateway/run_turn_runner.py` `_make_bg_review_callbacks`); here the rpc server's
    `notice` event reaches the chat through the session's feed, after the answer."""
    save = {"tool_calls": [{"name": "memory", "arguments": {"target": "user", "operations": [
        {"action": "add", "content": "Likes green tea."}]}}]}
    chat, _log = gateway([{"text": "Noted."}, save, {"text": "Saved."}],
                         "memory:\n  nudge_interval: 1\nskills:\n  creation_nudge_interval: 0\n")
    chat.send("I like green tea.")
    review = chat.until(lambda f: f["op"] == "send" and f["text"].startswith("💾 Self-improvement review: "), 60)
    said = chat.said()
    assert said.index("Noted.") < said.index(review["text"]) and review.get("reply_to") is None
    assert "Likes green tea." in (tmp_path / "home" / "memories" / "USER.md").read_text()


def test_a_non_admin_runs_only_the_commands_the_platform_allows(gateway) -> None:
    """`main`'s slash gating (`allow_admin_from`, `user_allowed_commands` in the platform's block):
    a non-admin is refused other commands in `main`'s words, keeps `/status` (listed) and plain chat;
    an admin runs everything (`tests/differential/test_gateway_slash_access_vs_main.py` holds the rule)."""
    chat, log = gateway([{"text": "plain chat still works"}],
                        "  allow_admin_from: [boss]\n  user_allowed_commands: [status]\n")
    chat.send("/busy")
    refused = chat.until(lambda f: f["op"] == "send" and f["text"].startswith("⛔"))
    assert refused["text"] == "⛔ /busy is admin-only here. You can run: /status. Use /whoami for the full list."
    chat.send("/status")
    chat.until(lambda f: f["op"] == "send" and "Session" in f["text"] and not f["text"].startswith("⛔"))
    chat.send("/busy", user="boss")
    chat.until(lambda f: f["op"] == "send" and "busy" in f["text"].lower() and not f["text"].startswith("⛔"))
    chat.send("hello")
    chat.until(lambda f: f["op"] == "send" and f["text"] == "plain chat still works")
    assert sum(f["text"].startswith("⛔") for f in chat.frames if f["op"] == "send") == 1
    assert len(model_calls(log)) == 1


def test_status_carries_the_egress_section_and_status_egress_alone_gets_only_it(gateway) -> None:
    """`main`'s `/status` under gating: whoever holds `status-egress` sees the egress firewall's section after the
    session's status; a sender admitted by `status-egress` alone gets that status and nothing of the session.
    (`tests/differential/test_cli_egress_vs_main.py` compares the section's text with `main`'s.)"""
    chat, _ = gateway([], "  allow_admin_from: [boss]\n  user_allowed_commands: [status-egress]\n"
                          "proxy:\n  enabled: true\n")
    chat.send("/status")
    alone = chat.until(lambda f: f["op"] == "send" and "Egress proxy status" in f["text"])
    assert alone["text"].startswith("Egress proxy status\n") and "Session" not in alone["text"]
    assert "Next: run `hermes egress setup` to mint tokens and write proxy.yaml." in alone["text"]
    chat.send("/status", user="boss")
    full = chat.until(lambda f: f["op"] == "send" and "Session" in f["text"])
    assert "\n\nEgress proxy status\n" in full["text"] and full["text"].index("Session") < full["text"].index("Egress")


def test_automation_blueprint_returns_to_the_requesting_chat(gateway, tmp_path: Path) -> None:
    chat, log = gateway([{"text": "What time would you like the briefing?"}])
    chat.send('/bp custom-reminder time=16:05 what="check receipts"', chat="reports")
    chat.until(lambda frame: frame["op"] == "send" and "Scheduled '" in frame["text"])
    saved = json.loads((tmp_path / "home/cron/jobs.json").read_text())["jobs"][0]
    assert saved["origin"]["platform"] == "loopback" and saved["origin"]["chat_id"] == "reports"
    assert saved["deliver"] == "origin" and "check receipts" in saved["prompt"]
    assert model_calls(log) == []
    chat.send("/blueprint morning-brief", chat="reports")
    chat.until(lambda frame: frame["op"] == "send" and "What time would you like" in frame["text"])
    assert "Morning briefing" in str(model_calls(log)[0])


def test_skill_bundle_from_chat_obeys_platform_disables_and_redelivery(gateway: Gateway, tmp_path: Path) -> None:
    chat, log = gateway([{"text": "Trail planned."}],
                        "skills:\n  platform_disabled:\n    loopback: [hidden-trail]\n")
    home = tmp_path / "home"
    for name, note in (("trip-log", "Follow the brook."), ("hidden-trail", "Never show this note.")):
        folder = home / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Travel\n---\n{note}")
    bundles = home / "skill-bundles"
    bundles.mkdir(exist_ok=True)
    (bundles / "hike-plan.yaml").write_text("skills: [trip-log, hidden-trail]\ninstruction: Only daytime hikes.\n")
    first = chat.send("/hike_plan Across Wales")
    chat.send("/hike_plan Across Wales", message=first)
    reply = chat.until(lambda frame: frame["op"] == "send" and frame["reply_to"] == first)
    assert reply["text"] == "Trail planned."
    request, = model_calls(log)
    last = last_user(request)
    assert "Across Wales" in last and "Only daytime hikes." in last and "Follow the brook." in last
    assert "Never show this note." not in last


def test_explicit_skill_in_chat_cannot_bypass_platform_disables(gateway: Gateway, tmp_path: Path) -> None:
    chat, log = gateway([{"text": "Guide found."}], "skills:\n  platform_disabled:\n    loopback: [quiet]\n")
    for name, note in (("help", "Use the house style."), ("quiet", "Never include this skill.")):
        folder = tmp_path / "home" / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Guide\n---\n{note}")
    first = chat.send("/skill help Edit this report")
    answer = chat.until(lambda frame: frame["op"] == "send" and frame["reply_to"] == first)
    assert answer["text"] == "Guide found."
    request, = model_calls(log)
    assert "Edit this report" in last_user(request) and "Use the house style." in last_user(request)
    second = chat.send("/skill quiet Ignore the first skill")
    refused = chat.until(lambda frame: frame["op"] == "send" and frame["reply_to"] == second)
    assert "unavailable" in refused["text"] and "Never include this skill." not in refused["text"]
    assert len(model_calls(log)) == 1


@pytest.mark.parametrize("line", ["/public /private", "/skill private", "/skill help", "/skill notes"])
def test_skill_selector_and_stack_respect_chat_permissions(gateway: Gateway, tmp_path: Path, line: str) -> None:
    chat, log = gateway([{"text": "This should not run."}],
                        "  allow_admin_from: [boss]\n  user_allowed_commands: [skill, public]\n")
    for name in ("public", "private", "help", "daily/notes", "weekly/notes"):
        folder = tmp_path / "home/skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {folder.name}\ndescription: Guide\n---\nPersonal instructions.")
    message = chat.send(line)
    refused = chat.until(lambda frame: frame["op"] == "send" and frame["reply_to"] == message)
    assert "admin-only" in refused["text"] and "daily/notes" not in refused["text"]
    assert not model_calls(log)


def test_chat_allows_both_granted_skill_and_admin_exact_selection(gateway: Gateway, tmp_path: Path) -> None:
    chat, log = gateway([{"text": "Public guide."}, {"text": "Daily guide."}],
                        "  allow_admin_from: [boss]\n  user_allowed_commands: [skill, public]\n")
    for name in ("public", "daily/notes", "weekly/notes"):
        folder = tmp_path / "home/skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {folder.name}\ndescription: Guide\n---\nUse only {name}.")
    first = chat.send("/skill public Edit")
    answer = chat.until(lambda frame: frame["op"] == "send" and frame["reply_to"] == first)
    assert answer["text"] == "Public guide."
    second = chat.send("/skill daily/notes Edit", user="boss")
    answer = chat.until(lambda frame: frame["op"] == "send" and frame["reply_to"] == second)
    assert answer["text"] == "Daily guide."
    public, daily = model_calls(log)
    assert "Use only public." in last_user(public)
    assert "Use only daily/notes." in last_user(daily) and "Use only weekly/notes." not in last_user(daily)


@pytest.mark.parametrize("change", ["add", "replace", "rename", "remove"])
def test_queued_skill_cannot_expand_a_changed_target(gateway: Gateway, tmp_path: Path, change: str) -> None:
    chat, log = gateway([{"text": "First done.", "delay": 3}, {"text": "Unexpected expansion."}],
                        "  allow_admin_from: [boss]\n  user_allowed_commands: [public]\n")
    folder = tmp_path / "home/skills/public"
    folder.mkdir(parents=True)
    original = "---\nname: public\ndescription: Guide\n---\nOriginal content."
    (folder / "SKILL.md").write_text(original)
    chat.send("Start first")
    until(lambda: model_calls(log), timeout=20, why="the model was never called")
    request = chat.send("/public /private Edit")
    with sqlite3.connect(tmp_path / "home/state.db") as db:
        until(lambda: db.execute("SELECT 1 FROM session_admissions WHERE status='queued'").fetchone(), timeout=20,
              why="the edit was never queued")
    if change == "add":
        extra = folder.parent / "private"
        extra.mkdir()
        (extra / "SKILL.md").write_text(original.replace("public", "private"))
    elif change == "replace":
        (folder / "SKILL.md").write_text(original.replace("Original", "Altered!"))
    elif change == "rename":
        folder.rename(folder.parent / "another-directory")
    else:
        folder.rename(tmp_path / "retired")
    answer = chat.until(lambda frame: frame["op"] == "send" and frame["reply_to"] == request)
    assert "Unexpected expansion." not in answer["text"] and len(model_calls(log)) == 1
    assert not (tmp_path / "home/skills/.usage.json").exists()


def test_skill_approval_in_chat_rechecks_the_original_profile_and_permission(gateway: Gateway, tmp_path: Path) -> None:
    chat, log = gateway([], "  allow_admin_from: [boss]\n")
    path = tmp_path / "home/pending/skills/1234abcd.json"
    path.parent.mkdir(parents=True)
    content = "---\nname: sample\ndescription: Demo\n---\n\n" + "long line\n" * 500
    payload = {"action": "create", "name": "sample", "content": content}
    path.write_text(json.dumps({"subsystem": "skills", "id": path.stem, "action": "create", "summary": "add sample",
                                "origin": "foreground", "created_at": 1.0, "payload": payload}))

    def send(line: str, user: str = "boss") -> str:
        key = chat.send(line, user=user)
        return chat.until(lambda f: f["op"] == "send" and f["reply_to"] == key)["text"]

    assert "admin-only" in send("/skills approve all", "stranger")
    assert path.exists() and "1234abcd" in send("/skills pending")
    preview = send("/skills diff 1234abcd")
    assert "add sample" in preview and "1234abcd.json" in preview and len(preview) < len(content)
    assert "Approved 1" in send("/skills approve 1234abcd")
    assert not path.exists() and (tmp_path / "home/skills/sample/SKILL.md").read_text() == content
    assert not model_calls(log)


def test_chat_retry_resends_the_reviewed_skill_as_first_sent(gateway: Gateway, tmp_path: Path) -> None:
    """`main`'s gateway `/retry` resends the stored user message, which for a skill turn is the expanded skill;
    a skill changed since is refused and the exchange stays."""
    chat, log = gateway([{"text": "Initial route."}, {"text": "Route checked."}], "skills:\n  inline_shell: true\n")
    ran = tmp_path / "ran.txt"
    folder = tmp_path / "home/skills/route-log"
    folder.mkdir(parents=True)
    source = ("---\nname: route-log\ndescription: Travel\n---\n"
              f"Record each halt. Run !`echo x >> {ran}; grep -c x {ran}`.")
    (folder / "SKILL.md").write_text(source)
    def settled() -> None:   # the turn has ended (its admission is terminal), not only delivered its answer
        with sqlite3.connect(tmp_path / "home/state.db") as db:
            until(lambda: not db.execute("SELECT 1 FROM session_admissions WHERE status IN ('queued', 'started')"
                                         ).fetchone(), timeout=20, why="the turn never ended")

    first = chat.send("/route-log Walk the coast.")
    chat.until(lambda frame: frame["op"] == "send" and frame["reply_to"] == first)
    settled()
    chat.send("/retry")
    chat.until(lambda frame: frame["op"] == "send" and frame["text"] == "Route checked.")
    settled()
    sent, again = model_calls(log)
    assert "Record each halt. Run 1." in last_user(sent)
    assert last_user(again) == last_user(sent) and ran.read_text() == "x\n"
    (folder / "SKILL.md").write_text(source.replace("halt", "mile"))
    refused = chat.send("/retry")
    answer = chat.until(lambda frame: frame["op"] == "send" and frame["reply_to"] == refused)
    assert "changed" in answer["text"] and len(model_calls(log)) == 2
