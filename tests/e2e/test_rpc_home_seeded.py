"""The RPC server gives a fresh home its layout and SOUL.md on start, as `main` does on its first config load
(hermes_cli/config.py ensure_hermes_home -> _ensure_default_soul_md) and as this tree's CLI does. Before, a home only
the desktop or the terminal UI had used had no SOUL.md: nothing for the person to edit, and /context listed no file
where main lists it (slash's gateway /context comparison found the same gap on the gateway side)."""

from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

from hermes.agent.prompt import DEFAULT_IDENTITY

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_a_fresh_home_has_its_soul_once_the_server_starts(stdio: Any) -> None:
    peer, log = stdio([{"text": "Hi."}])
    peer.call("session.follow", {"session": "s"})
    peer.call("turn.send", {"session": "s", "request": "a", "text": "hello", "create": {}})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    home = log.parent / "home"
    assert (home / "SOUL.md").read_text().strip() == DEFAULT_IDENTITY.strip()
    assert all((home / folder).is_dir() for folder in ("sessions", "logs", "memories", "skills"))
