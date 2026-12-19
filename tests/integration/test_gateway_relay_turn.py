"""A Team Gateway (relay) chat through the real gateway process: `hermes gateway run` with a scratch home dials
`relay_connector_standin.py` (main's connector contract on aiohttp), `tests/e2e/fake_provider.py` is the model.

What the person on the fronted platform sees, as frames the connector is asked to send: the processing reaction
on their message (Telegram's 👀, swapped for 👍 when the turn ends, as main's relay acks), the typing indicator,
the reply, and the file the reply attaches (uploaded to the connector, then sent by reference). Against a
connector predating `supported_ops` the same turn sends no reaction and no file op, and the chat is told "⚠️
Couldn't deliver the image attachment." (main's relay posts the same words from its adapter's fallback).
"""

import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from relay_connector_standin import GATEWAY_ID, SECRET, Connector
from tests.e2e import fake_provider

HERMES = str(Path(sys.executable).parent / "hermes")
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c63f8cfc0f01f0005010201a0f6a9e70000000049454e44ae426082")
pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def gateway(tmp_path: Path) -> Iterator[Callable[[list[dict[str, Any]]], tuple[Connector, Path]]]:
    procs: list[subprocess.Popen[bytes]] = []
    closers: list[Callable[[], object]] = []

    def start(steps: list[dict[str, Any]], *, legacy: bool = False, dotenv: str = "") -> tuple[Connector, Path]:
        connector = Connector()
        closers.append(connector.close)
        if legacy:
            connector.legacy("telegram")
        home = tmp_path / "home"
        home.mkdir()
        server = fake_provider.serve(steps, tmp_path / "requests.jsonl")
        closers.append(lambda: (server.shutdown(), server.server_close()))
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake\n{dotenv}")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "GATEWAY_RELAY_", "TELEGRAM_"))}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC",
                "GATEWAY_RELAY_URL": connector.url, "GATEWAY_RELAY_ID": GATEWAY_ID, "GATEWAY_RELAY_SECRET": SECRET,
                "GATEWAY_RELAY_PLATFORMS": "telegram",
                "GATEWAY_RELAY_BOT_IDS": json.dumps({"telegram": {"botId": "bot-1"}})}
        procs.append(subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, cwd=home,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return connector, home

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=20)
    for close in reversed(closers):
        close()


NOTE = "📬 No home channel is set for Telegram."   # the first-contact note (a relay platform has no home channel)


def _ops(connector: Connector) -> list[tuple[str, ...]]:
    found: list[tuple[str, ...]] = []
    for action in connector.actions():
        if action["op"] == "send" and action["content"].startswith(NOTE):
            continue
        match action["op"]:
            case "react":
                found.append(("react", action["emoji"], "remove" if action["remove"] else "add"))
            case "send":
                found.append(("send", action["content"]))
            case "send_media":
                found.append(("send_media", action["media_kind"], action["content"]))
            case other:
                found.append((other,))
    return found


def test_a_turn_reacts_types_replies_and_sends_its_file(gateway, tmp_path: Path) -> None:
    chart = tmp_path / "chart.png"
    chart.write_bytes(PNG)
    connector, _home = gateway([{"text": f"Here is the chart.\nMEDIA:{chart}"}])
    connector.wait(lambda: connector.hellos, timeout=60)
    connector.user_says("draw me a chart")
    connector.wait(lambda: ("react", "👍", "add") in _ops(connector), timeout=60)
    ops = _ops(connector)   # reactions are never waited for: their order against the sends is not fixed
    assert [op for op in ops if op[0] == "react"] == [("react", "👀", "add"), ("react", "👀", "remove"),
                                                      ("react", "👍", "add")]
    assert [op for op in ops if op[0] in ("send", "send_media")] == [("send", "Here is the chart."),
                                                                     ("send_media", "image", "")]
    assert ("typing",) in _ops(connector)
    assert [(name, kind, data) for name, kind, data in connector.uploads.values()] == [
        ("chart.png", "image/png", PNG)]
    assert connector.acks == ["b-m1"]
    assert all(a["chat_id"] == "common" for a in connector.actions())


def test_a_legacy_connector_gets_text_only(gateway, tmp_path: Path) -> None:
    chart = tmp_path / "chart.png"
    chart.write_bytes(PNG)
    connector, _home = gateway([{"text": f"Here is the chart.\nMEDIA:{chart}"}], legacy=True)
    connector.wait(lambda: connector.hellos, timeout=60)
    connector.user_says("draw me a chart")
    connector.wait(lambda: len([op for op in _ops(connector) if op[0] == "send"]) >= 2, timeout=60)
    sends = [op for op in _ops(connector) if op[0] != "typing"]
    assert sends[0] == ("send", "Here is the chart.")
    assert sends[1] == ("send", "⚠️ Couldn't deliver the image attachment.")   # main's relay posts these words
    assert not [op for op in _ops(connector) if op[0] in ("react", "send_media")]
    assert not connector.uploads


def _prompts(connector: Connector) -> list[dict[str, Any]]:
    return [action for action in connector.actions() if action["op"] == "prompt"]


def test_an_approval_is_a_prompt_and_a_press_answers_it(gateway, tmp_path: Path) -> None:
    """The model runs `rm -rf` on a directory: the approval card reaches the chat as a `prompt` (main's base card,
    the four choices as options); the person's press (`prompt_response`) answers it, the chat is told "✅ Approved
    once" (main's relay ack) and the command runs. A second press of the same prompt, a press of a sibling gateway's
    prompt and one of this gateway's prompt ids it never sent are each consumed (acknowledged, never read as a
    message); the last is told main's "no longer waiting". Another person's press after the answer is told it
    expired (REASONS: main ignores it)."""
    target = tmp_path / "work" / "victim"
    target.mkdir(parents=True)
    connector, _home = gateway([{"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]},
                                {"text": "Removed."}])
    connector.wait(lambda: connector.hellos, timeout=60)
    connector.user_says("delete it")
    connector.wait(lambda: _prompts(connector), timeout=60)
    [prompt] = _prompts(connector)
    assert prompt["prompt_kind"] == "approval"
    assert prompt["content"].startswith(f"⚠️ Hermes wants to run a command that needs your OK\n\n```\nrm -rf {target}\n"
                                        f"```\nWhy it was flagged: ")
    assert prompt["content"].endswith("\n\nIf you don't answer within 5 minutes it will NOT run.")
    assert prompt["options"] == [{"id": "once", "label": "Allow Once", "style": "primary"},
                                 {"id": "session", "label": "Allow Session"},
                                 {"id": "always", "label": "Always Allow"},
                                 {"id": "deny", "label": "Deny", "style": "danger"}]
    assert target.exists()
    connector.user_presses(prompt["prompt_id"], "once", press="p1")
    connector.wait(lambda: ("send", "Removed.") in _ops(connector), timeout=60)
    assert not target.exists()
    connector.wait(lambda: ("send", "✅ Approved once") in _ops(connector), timeout=60)   # main's relay ack
    nonce = prompt["prompt_id"].split(".")[0]
    connector.user_presses(prompt["prompt_id"], "once", press="p2")   # a double tap
    connector.user_presses("abcdef.00000000" if nonce != "abcdef" else "fedcba.00000000", "deny", press="p3")
    connector.user_presses(f"{nonce}.00000000", "deny", press="p4")   # ours, but never sent
    connector.wait(lambda: {"b-p1", "b-p2", "b-p3", "b-p4"} <= set(connector.acks), timeout=60)
    stale = "⌛ That prompt is no longer waiting for an answer. Send your reply as a normal message."
    connector.wait(lambda: ("send", stale) in _ops(connector), timeout=60)
    # someone else (their own conversation in this DM), after the answer: the gateway's line
    connector.user_presses(prompt["prompt_id"], "deny", user="u2", press="p5")
    late = "⌛ Approval expired"
    connector.wait(lambda: ("send", late) in _ops(connector), timeout=60)
    sends = [op for op in _ops(connector) if op[0] == "send"]
    assert [sends.count(("send", t)) for t in ("✅ Approved once", stale, late, "Removed.")] == [1, 1, 1, 1]
    assert sends[-2:] == [("send", stale), ("send", late)]
    assert len(_prompts(connector)) == 1


def test_a_relay_platform_has_the_home_channel_its_platform_has(gateway) -> None:
    """`main`'s relay asks the gateway config for the fronted platform's home channel (`egress._home_channel_id`):
    with TELEGRAM_HOME_CHANNEL set, a relay Telegram DM is not told "📬 No home channel is set" (before, a relay
    platform was built without one, so every first DM got that note)."""
    connector, _home = gateway([{"text": "hello back"}], dotenv="TELEGRAM_HOME_CHANNEL=common\n")
    connector.wait(lambda: connector.hellos, timeout=60)
    connector.user_says("hello")
    connector.wait(lambda: ("send", "hello back") in _ops(connector), timeout=60)
    assert not [a for a in connector.actions() if a["op"] == "send" and a["content"].startswith(NOTE)]


def test_a_picture_the_connector_rehosted_reaches_the_model(gateway, tmp_path: Path) -> None:
    """The contract's inbound media: the connector re-hosts a platform file as `<connector>/relay/media/<id>`; the
    gateway reads it with its bearer and the model gets the picture (described, as the fake model has no vision)
    with the words. Before, a relay message's files were dropped (and a file without words was not delivered)."""
    connector, _home = gateway([{"text": "A tiny picture."}])
    connector.wait(lambda: connector.hellos, timeout=60)
    url = connector.user_sends("photo.png", PNG, "image/png", "image", text="what is this?")
    connector.wait(lambda: ("send", "A tiny picture.") in _ops(connector), timeout=60)
    assert connector.downloads == [url.rsplit("/", 1)[1]]
    users = [fake_provider.words(m["content"] if isinstance(m["content"], str) else
                                 " ".join(p.get("text", "") for p in m["content"]))
             for body in (json.loads(line)["body"] for line in (tmp_path / "requests.jsonl").read_text().splitlines())
             if body.get("tools") for m in body["messages"] if m["role"] == "user"]
    assert users and "[The user sent an image" in users[-1] and users[-1].endswith("what is this?")


def test_a_file_the_connector_only_links_is_named_to_the_model_not_fetched(gateway, tmp_path: Path) -> None:
    """A platform link the connector passed through (not a re-host) is never fetched with the gateway's bearer; a
    message of only such a file still reaches the model, as main's note "[The user sent an attachment (file) that
    could not be retrieved.]" (main's relay drops a file it could not read the same way)."""
    connector, _home = gateway([{"text": "Noted."}])
    connector.wait(lambda: connector.hellos, timeout=60)
    connector.user_links("https://cdn.example.invalid/attachments/1/photo.png", "image/png", "image")
    connector.wait(lambda: ("send", "Noted.") in _ops(connector), timeout=60)
    assert connector.downloads == []
    users = [m["content"] for body in (json.loads(line)["body"] for line in
                                       (tmp_path / "requests.jsonl").read_text().splitlines())
             if body.get("tools") for m in body["messages"] if m["role"] == "user"]
    assert fake_provider.words(str(users[-1])) == "[The user sent an attachment (file) that could not be retrieved.]"
