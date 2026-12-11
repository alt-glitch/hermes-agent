"""Buzz through the real gateway process against a stand-in community (`buzz_standin.py`): a Nostr
relay that checks our NIP-42 signature, and the `buzz` CLI.

What a Buzz user sees: in a channel the agent answers only when addressed (`@Chip`), in the message's
thread, the mention taken out of what the model reads, and the message marked 👀; the same event
delivered again after the relay dropped the socket is answered once; a DM is answered without a
mention; the conversation cursor is kept where `main` kept it; with `poll` the CLI is polled; a file
linked from the relay reaches the model and a file the model names is uploaded; a key the relay
refuses is retried (as `main` retried it) when `websocket` is required, saying why, and a malformed
key keeps Buzz down and says why.
"""
from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from buzz_standin import ALICE, DMID, ME_KEY, TOWN, Relay, append, event
from platform_world import World, log_says, user_texts

from hermes.gateway.platforms.buzz._nostr import public_key

pytestmark = pytest.mark.platforms("posix")
ME = public_key(ME_KEY)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _start(world: World, steps: list[dict[str, object]], *, env: dict[str, str] | None = None,
           accept: bool = True, media: dict[str, str] | None = None) -> tuple[Relay, Path, Path, Path]:
    folder = world.root / "community"
    folder.mkdir()
    relay = Relay(folder, ME, accept=accept)
    world.closers.append(relay.close)
    (folder / "state.json").write_text(json.dumps({
        "me": {"pubkey": ME, "display_name": "Chip"}, "people": {ALICE: "alice"},
        "channels": [{"channel_id": TOWN, "name": "town", "description": "all hands"}],
        "dms": [{"dm_id": DMID}], "media": {k.replace("RELAY", relay.url): v for k, v in (media or {}).items()}}))
    cli = world.root / "buzz"
    cli.write_text(f"#!/bin/sh\nexec {sys.executable} {Path(__file__).parent / 'buzz_standin.py'} cli \"$@\"\n")
    cli.chmod(0o755)
    variables = {"BUZZ_RELAY_URL": relay.url, "BUZZ_PRIVATE_KEY": ME_KEY, "BUZZ_CLI_PATH": str(cli),
                 "BUZZ_STANDIN_DIR": str(folder), "BUZZ_ALLOWED_USERS": ALICE, "BUZZ_POLL_INTERVAL": "1",
                 **(env or {})}
    block = f"platforms:\n  buzz:\n    home_channel:\n      chat_id: '{TOWN}'\n"
    home, log = world.gateway(steps, config=block, env=variables, strip=("BUZZ_",))
    return relay, folder, home, log


def _calls(folder: Path, *command: str) -> list[dict[str, Any]]:
    path = folder / "calls.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [r for r in rows if r["argv"][: len(command)] == list(command)]


def _wait(check: Any, timeout: float = 30) -> Any:
    deadline = time.monotonic() + timeout
    while not (found := check()):
        if time.monotonic() > deadline:
            raise AssertionError("not reached")
        time.sleep(0.05)
    return found


def test_a_channel_answers_only_when_addressed_once(world: World) -> None:
    relay, folder, home, log = _start(world, [{"text": "**hi** alice"}, {"text": "in the DM"}])
    log_says(home, "buzz connected as Chip")
    _wait(relay.authenticated)
    append(folder, TOWN, event(TOWN, "just chatting"))
    addressed = event(TOWN, "@Chip what's up?", tags=[["p", ME]])
    append(folder, TOWN, addressed)
    sent = _wait(lambda: _calls(folder, "messages", "send"))
    assert sent[0]["stdin"] == "**hi** alice" and sent[0]["argv"][-2:] == ["--reply-to", addressed["id"]]
    assert sent[0]["key"] == ME_KEY and sent[0]["leaked"] == []
    _wait(lambda: _calls(folder, "reactions", "add"))
    relay.drop()
    _wait(relay.authenticated, timeout=40)
    append(folder, DMID, event(DMID, "hello privately"))
    _wait(lambda: len(_calls(folder, "messages", "send")) >= 2)
    time.sleep(1.0)
    assert user_texts(log) == ["what's up?", "hello privately"]
    cursors = json.loads((home / "buzz" / "channel-cursors.json").read_text())
    assert cursors["identity"] == ME and cursors["relay"] == relay.url
    assert addressed["id"] in cursors["channels"][TOWN]["seen"] and cursors["channels"][DMID]["chat_type"] == "dm"
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert f"agent:main:buzz:group:{TOWN}:{ALICE}" in keys and f"agent:main:buzz:dm:{DMID}" in keys


def test_polling_and_files_both_ways(world: World, tmp_path: Path) -> None:
    report = tmp_path / "report.pdf"
    report.write_bytes(b"%PDF-1.4")
    sha = "ab" * 32
    _relay, folder, home, _log = _start(
        world, [{"text": "a cat"}, {"text": f"Here:\nMEDIA:{report}"}], env={"BUZZ_TRANSPORT": "poll"},
        media={f"RELAY/media/{sha}.jpg": b"\xff\xd8\xff\xe0jpeg".hex()})
    log_says(home, "buzz connected as Chip")
    url = f"{_relay.url}/media/{sha}.jpg"
    append(folder, DMID, event(DMID, f"what is this? ![cat]({url})"))
    _wait(lambda: _calls(folder, "messages", "send"), timeout=40)
    assert _calls(folder, "messages", "get") and _calls(folder, "media", "get")
    staged = list((home / "attachments").rglob("*.jpg"))
    assert len(staged) == 1 and staged[0].read_bytes() == b"\xff\xd8\xff\xe0jpeg"
    append(folder, DMID, event(DMID, "send the report"))
    files = _wait(lambda: [c for c in _calls(folder, "messages", "send") if "--file" in c["argv"]], timeout=40)
    assert files[0]["argv"][files[0]["argv"].index("--file") + 1] == str(report)


def test_a_refused_identity_is_retried_and_says_why(world: World) -> None:
    relay, _folder, home, _log = _start(world, [], env={"BUZZ_TRANSPORT": "websocket"}, accept=False)
    log_says(home, "buzz disconnected (Buzz WebSocket AUTH rejected: auth-required: not a member", 60)
    assert relay.auths and relay.auths[0]["pubkey"] == ME


def test_a_malformed_key_says_why(world: World) -> None:
    _relay, _folder, home, _log = _start(world, [], env={"BUZZ_PRIVATE_KEY": "nsec1notakey"})
    content = log_says(home, "Buzz stays down")
    assert "Buzz: invalid owner-auth configuration — the Buzz private key must be an nsec or 64 hex characters" \
        in content
