"""What a conversation tells its tools and what it tears down, through a real `Session` and the
scripted provider: a background command's completion notice is promised only where a later turn can
deliver it, and closing the conversation stops what its tools started to outlive a call."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from tests.integration.test_agent_delegation import ONE_SHOT, provider, tool_results

from hermes.agent import Session, SessionOptions

CHAT = SessionOptions(source="cli")
BACKGROUND = {"tool_calls": [{"name": "terminal", "arguments": {
    "command": "sleep 60", "background": True, "notify_on_complete": True}}]}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # a zombie is gone for our purposes
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return True


@pytest.mark.parametrize(("options", "promised"), [(ONE_SHOT, False), (CHAT, True)])
def test_a_completion_notice_is_promised_only_where_a_later_turn_can_deliver_it(
        tmp_path: Path, options: SessionOptions, promised: bool) -> None:
    with provider(tmp_path, {"": [BACKGROUND, {"text": "Started."}]}) as (home, environ, work, _log), \
            Session.open(home, environ=environ, cwd=work, options=options) as session:
        session.run_turn("Run it in the background.")
        (result,) = tool_results(session)
    assert result["exit_code"] == 0, result
    assert ("notify_unsupported" not in result) is promised, json.dumps(result)


def test_closing_the_conversation_stops_its_background_commands(tmp_path: Path) -> None:
    with provider(tmp_path, {"": [BACKGROUND, {"text": "Started."}]}) as (home, environ, work, _log):
        session = Session.open(home, environ=environ, cwd=work, options=CHAT)
        try:
            session.run_turn("Run it in the background.")
            (result,) = tool_results(session)
            pid = result["pid"]
            assert _alive(pid)
        finally:
            session.close()
        deadline = time.monotonic() + 10
        while _alive(pid) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not _alive(pid), "the background command outlived its conversation"
