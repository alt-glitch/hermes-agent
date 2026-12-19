"""Deleting a conversation through the server runs the profile's `on_session_delete` shell hooks with `main`'s
payload (session_retention.emit_session_deleted: `session_id`, `reason`, `profile`), through the real server
(`python -m hermes.rpc --stdio`). Before, `on_session_delete` was accepted in config.yaml and never ran (users' note:
the deletes told plugins' `session.end`, not the shell hooks)."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_a_deleted_conversation_runs_the_delete_hook_once_with_mains_payload(world: Any, stdio: Any,
                                                                               tmp_path: Path) -> None:
    home, _log = world([{"text": "Hi."}])
    heard = tmp_path / "heard.jsonl"
    script = tmp_path / "hook.py"
    script.write_text(f"import sys\nopen({str(heard)!r}, 'a').write(sys.stdin.read().strip() + '\\n')\nprint('{{}}')\n")
    with (home / "config.yaml").open("a") as config:
        config.write(f"hooks_auto_accept: true\nhooks:\n  on_session_delete:\n"
                     f"    - command: {json.dumps(f'{sys.executable} {script}')}\n")
    peer, _ = stdio(None)
    peer.call("session.follow", {"session": "gone"})
    peer.call("turn.send", {"session": "gone", "request": "a", "text": "hello", "create": {}})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    assert not heard.exists()
    assert peer.call("sessions.delete", {"session": "gone"})["deleted"] is True
    [line] = heard.read_text().splitlines()   # main's hook stdin: the session at the top, the rest under `extra`
    event = json.loads(line)
    assert (event["hook_event_name"], event["session_id"]) == ("on_session_delete", "gone")
    assert (event["extra"]["reason"], event["extra"]["profile"]) == ("delete", "default")
