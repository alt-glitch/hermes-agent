"""Photon through the real gateway process, which starts a stand-in sidecar (`photon_standin.py`) as
it starts the real one.

What a Photon iMessage user sees: a DM is answered once, as Markdown iMessage renders (plain text
when the reply holds a URL, a preview card when it is only a URL), and the same event streamed
again after the stream dropped is not answered twice; a tapback on the bot's message reaches the
model as `reaction:added:<emoji>` quoting that message; in a group with `require_mention` only a
message naming the bot is answered, its wake word taken out; a picture reaches the model and a file
the model names reaches the chat; credentials Photon refuses keep the platform down and say why.
"""
from __future__ import annotations

import base64
import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import World, free_port, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")
ALICE = "+15550001111"
DM = f"any;-;{ALICE}"
GROUP = "any;+;chat123456"
STANDIN = Path(__file__).parent / "photon_standin.py"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


class Control:
    def __init__(self, root: Path) -> None:
        self.dir = root / "standin"
        self.dir.mkdir()
        self.serial = 0

    def push(self, event: dict[str, Any]) -> None:
        self.serial += 1
        target = self.dir / "inbox" / f"{self.serial:05d}.json"
        target.with_suffix(".tmp").write_text(json.dumps(event))
        target.with_suffix(".tmp").rename(target)

    def calls(self, path: str | None = None) -> list[dict[str, Any]]:
        log = self.dir / "calls.jsonl"
        rows = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return [r["body"] for r in rows if path is None or r["path"] == path]

    def wait(self, check: Any, timeout: float = 30) -> Any:
        deadline = time.monotonic() + timeout
        while not (found := check()):
            if time.monotonic() > deadline:
                raise AssertionError(f"not reached; calls: {self.calls()[-10:]}")
            time.sleep(0.05)
        return found


def _event(message_id: str, content: dict[str, Any], *, space: str = DM, sender: str = ALICE) -> dict[str, Any]:
    kind = "group" if space == GROUP else "dm"
    return {"messageId": message_id, "space": {"id": space, "type": kind, "phone": ALICE if kind == "dm" else None},
            "sender": {"id": sender}, "content": content, "timestamp": "2026-12-01T10:00:00.000Z"}


def _start(world: World, steps: list[dict[str, object]], *, env: dict[str, str] | None = None,
           config: str = "") -> tuple[Control, Path, Path]:
    control = Control(world.root)
    folder = world.root / "sidecar"
    folder.mkdir()
    (folder / "index.mjs").write_text("// the stand-in runs instead\n")
    node = world.root / "node"
    node.write_text(f"#!/bin/sh\nexec {sys.executable} {STANDIN} \"$@\"\n")
    node.chmod(0o755)
    variables = {"PHOTON_PROJECT_ID": "proj-1", "PHOTON_PROJECT_SECRET": "secret-1", "PHOTON_NODE_BIN": str(node),
                 "PHOTON_SIDECAR_DIR": str(folder), "PHOTON_SIDECAR_PORT": str(free_port()),
                 "PHOTON_STANDIN_DIR": str(control.dir), "PHOTON_ALLOWED_USERS": ALICE, **(env or {})}
    block = f"platforms:\n  photon:\n    home_channel:\n      chat_id: '{DM}'\n{config}"
    home, log = world.gateway(steps, config=block, env=variables, strip=("PHOTON_",))
    return control, home, log


def test_a_dm_is_answered_once_as_imessage_shows_it(world: World) -> None:
    control, home, log = _start(world, [{"text": "**Done.**"}, {"text": "see [the page](https://x.example/a) **now**"},
                                        {"text": "https://x.example/b"}, {"text": "glad it helped"}])
    log_says(home, "photon connected as")
    control.wait(lambda: control.calls("GET /inbound"))
    started = json.loads((control.dir / "started.jsonl").read_text().splitlines()[0])
    assert started["argv"][0].endswith("index.mjs") and started["watch"] == "1" and started["project"] == "proj-1"
    first = _event("m1", {"type": "text", "text": "remind me at 5"})
    control.push(first)
    sent = control.wait(lambda: control.calls("/send"))
    assert sent[0] == {"spaceId": DM, "text": "**Done.**", "format": "markdown"}
    (control.dir / "drop").write_text("")
    control.wait(lambda: len(control.calls("GET /inbound")) >= 2, timeout=40)
    control.push(first)   # streamed again: answered once
    control.push(_event("m2", {"type": "text", "text": "a link?"}))
    control.wait(lambda: len(control.calls("/send")) >= 2)
    control.push(_event("m3", {"type": "text", "text": "only the link"}))
    rich = control.wait(lambda: control.calls("/send-richlink"))
    assert rich[0] == {"spaceId": DM, "url": "https://x.example/b"}
    assert control.calls("/send")[1] == {"spaceId": DM, "text": "see the page\nhttps://x.example/a now",
                                         "format": "markdown"}
    control.push(_event("m4", {"type": "reaction", "emoji": "👍", "targetMessageId": "out-1",
                               "targetDirection": None, "targetText": "Done."}))
    control.wait(lambda: len(control.calls("/send")) >= 3)
    texts = user_texts(log)
    assert texts[:3] == ["remind me at 5", "a link?", "only the link"]
    assert texts[3] == '[Replying to your previous message: "Done."]\n\nreaction:added:👍'
    assert control.calls("/typing")
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert f"agent:main:photon:dm:{DM}" in keys


def test_groups_answer_only_their_wake_word(world: World) -> None:
    control, home, log = _start(world, [{"text": "hi all"}], env={"PHOTON_REQUIRE_MENTION": "true"})
    log_says(home, "photon connected as")
    control.wait(lambda: control.calls("GET /inbound"))
    control.push(_event("g1", {"type": "text", "text": "just chatting"}, space=GROUP))
    control.push(_event("g2", {"type": "text", "text": "Hermes, what's up?"}, space=GROUP))
    sent = control.wait(lambda: control.calls("/send"))
    time.sleep(1.0)
    assert [(s["spaceId"], s["text"]) for s in control.calls("/send")] == [(GROUP, "hi all")] == [
        (s["spaceId"], s["text"]) for s in sent]
    assert user_texts(log) == ["what's up?"]


def test_a_picture_in_and_a_file_out(world: World, tmp_path: Path) -> None:
    report = tmp_path / "report.pdf"
    report.write_bytes(b"%PDF-1.4")
    control, home, _log = _start(world, [{"text": "a cat"}, {"text": f"Here:\nMEDIA:{report}"}])
    log_says(home, "photon connected as")
    control.wait(lambda: control.calls("GET /inbound"))
    data = base64.b64encode(b"\xff\xd8\xff\xe0jpeg").decode()
    control.push(_event("p1", {"type": "group", "items": [
        {"id": "i0", "content": {"type": "text", "text": "what is this?"}},
        {"id": "i1", "content": {"type": "attachment", "name": "cat.jpg", "mimeType": "image/jpeg", "size": 8,
                                 "data": data, "encoding": "base64"}}]}))
    control.wait(lambda: control.calls("/send"))
    staged = list((home / "attachments").rglob("*.jpg"))
    assert len(staged) == 1 and staged[0].read_bytes() == b"\xff\xd8\xff\xe0jpeg"
    control.push(_event("p2", {"type": "text", "text": "send the report"}))
    files = control.wait(lambda: control.calls("/send-attachment"))
    assert files[0] == {"spaceId": DM, "path": str(report), "kind": "attachment", "mimeType": "application/pdf"}


def test_refused_credentials_keep_photon_down(world: World) -> None:
    _control, home, _log = _start(world, [], env={"PHOTON_STANDIN_REFUSE": "1"})
    content = log_says(home, "photon stays down")
    assert ("Photon refused the project credentials (photon-sidecar: Photon refused the project credentials: "
            "401 UNAUTHORIZED). Check PHOTON_PROJECT_ID and PHOTON_PROJECT_SECRET, or run: hermes photon setup"
            ) in content
