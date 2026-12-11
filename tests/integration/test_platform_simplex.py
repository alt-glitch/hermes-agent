"""SimpleX through the real gateway process against a local simplex-chat daemon (`simplex_standin.py`).

What a SimpleX user sees: a DM is answered once, its text exactly as the model wrote it (SimpleX
renders its own Markdown), sent to the contact by id; the same chat item arriving again after the
daemon's socket dropped is not answered twice; groups are ignored unless allowed, and an allowed
group's answer goes to the group; a contact request is accepted; a picture whose transfer has not
started is received from the daemon and reaches the model, and a file the model names reaches the
chat; a URL that is not a WebSocket keeps SimpleX down and says why.
"""
from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import World, log_says, user_texts
from simplex_standin import ALICE, StandIn

pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _start(world: World, standin: StandIn, steps: list[dict[str, object]], *,
           env: dict[str, str] | None = None) -> tuple[Path, Path]:
    world.closers.append(standin.close)
    block = (f"platforms:\n  simplex:\n    home_channel:\n      chat_id: '{ALICE}'\n"
             f"    extra:\n      files_folder: {standin.files}\n")
    variables = {"SIMPLEX_WS_URL": standin.url, "SIMPLEX_ALLOWED_USERS": f"{ALICE}", **(env or {})}
    home, log = world.gateway(steps, config=block, env=variables, strip=("SIMPLEX_", "HERMES_SIMPLEX"))
    log_says(home, "simplex connected as")
    standin.wait(standin.connected)
    return home, log


def test_a_dm_is_answered_once(world: World, tmp_path: Path) -> None:
    standin = StandIn(tmp_path, answer_text=False)
    home, log = _start(world, standin, [{"text": "**Done.** See `notes.md`"}, {"text": "second"}])
    first = standin.item(StandIn.direct(), "remind me at 5", item_id=41)
    standin.push(first)
    sent = standin.wait(standin.sent)
    assert sent[0] == ("@5", {"msgContent": {"type": "text", "text": "**Done.** See `notes.md`"}})
    standin.drop()
    standin.wait(standin.connected, timeout=40)
    standin.push(first)   # the same item again: answered once
    standin.push(standin.item(StandIn.direct(), "and at 6", item_id=42))
    standin.wait(lambda: len(standin.sent()) >= 2)
    time.sleep(1.0)
    assert [item["msgContent"]["text"] for _, item in standin.sent()] == ["**Done.** See `notes.md`", "second"]
    assert user_texts(log) == ["remind me at 5", "and at 6"]
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert f"agent:main:simplex:dm:{ALICE}" in keys


def test_groups_are_ignored_unless_allowed(world: World, tmp_path: Path) -> None:
    standin = StandIn(tmp_path)
    _home, log = _start(world, standin, [{"text": "hi team"}],
                        env={"SIMPLEX_GROUP_ALLOWED": "12", "SIMPLEX_ALLOW_ALL_USERS": "true"})
    standin.push(standin.item(StandIn.group(99, "Other"), "elsewhere", item_id=1, member="m-x"))
    standin.push(standin.item(StandIn.group(12), "hello bot", item_id=2, member="m/A+b=="))
    sent = standin.wait(standin.sent)
    time.sleep(1.0)
    assert [(target, item["msgContent"]["text"]) for target, item in sent] == [("#12", "hi team")]
    assert user_texts(log) == ["hello bot"]


def test_contact_requests_are_accepted(world: World, tmp_path: Path) -> None:
    standin = StandIn(tmp_path)
    _start(world, standin, [])
    standin.contact_request(31)
    standin.wait(lambda: "/accept 31" in standin.commands)


def test_a_picture_in_and_a_file_out(world: World, tmp_path: Path) -> None:
    files = tmp_path / "daemon-files"
    files.mkdir()
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    report = tmp_path / "report.pdf"
    report.write_bytes(b"%PDF-1.4")
    standin = StandIn(files)
    home, _log = _start(world, standin, [{"text": "a cat"}, {"text": f"Here:\nMEDIA:{report}"}])
    offered = standin.offer_file(77, "cat.jpg", b"\xff\xd8\xff\xe0jpeg")
    standin.push(standin.item(StandIn.direct(), "what is this?", item_id=50, kind="image", file=offered))
    standin.wait(standin.sent)
    assert "/freceive 77" in standin.commands
    staged = list((home / "attachments").rglob("*.jpg"))
    assert len(staged) == 1 and staged[0].read_bytes() == b"\xff\xd8\xff\xe0jpeg"
    standin.push(standin.item(StandIn.direct(), "send the report", item_id=51))
    found = standin.wait(lambda: [i for _, i in standin.sent() if i.get("filePath")])
    assert found[0] == {"filePath": str(report), "msgContent": {"type": "file", "text": ""}}


def test_a_url_that_is_not_a_websocket_keeps_simplex_down(world: World, tmp_path: Path) -> None:
    home, _log = world.gateway([], config="", env={"SIMPLEX_WS_URL": "http://127.0.0.1:5225"},
                               strip=("SIMPLEX_",))
    content = log_says(home, "simplex stays down")
    assert "SIMPLEX_WS_URL 'http://127.0.0.1:5225' is not a WebSocket URL" in content
