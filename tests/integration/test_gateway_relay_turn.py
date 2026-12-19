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

    def start(steps: list[dict[str, Any]], *, legacy: bool = False) -> tuple[Connector, Path]:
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
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake\n")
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
