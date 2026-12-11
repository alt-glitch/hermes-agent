"""What a conversation tells its tools and what it tears down, through a real `Session` and the
scripted provider: a background command's completion notice is promised only where a later turn can
deliver it, and closing the conversation stops what its tools started to outlive a call."""

import json
import os
import select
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


def _ends_within(pid: int, seconds: float) -> bool:
    """The process *pid* ends within *seconds*: its pidfd turns readable when it exits."""
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return True
    try:
        return bool(select.select([fd], [], [], seconds)[0])
    finally:
        os.close(fd)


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
        assert _ends_within(pid, 10), "the background command outlived its conversation"


def test_an_mcp_servers_sampling_request_goes_to_the_mcp_side_model(tmp_path: Path) -> None:
    """`ToolContext.sampler`: `main`'s `SamplingHandler` request (`tools/mcp/elicitation.py`): the server's
    system prompt first with Unicode tag characters removed, its messages, the model it names."""
    with provider(tmp_path, {"": []}, "auxiliary:\n  mcp:\n    timeout: 12\n") as (home, environ, work, log), \
            Session.open(home, environ=environ, cwd=work, options=CHAT) as session:
        sampler = session._tools.sampler
        assert sampler is not None
        text, model = sampler("Be brief.\U000e0041", [("user", "Sum 2 and 2."), ("assistant", "4"), ("user", "Why?")],
                              64, "named-model")
    (body,) = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    assert body["messages"] == [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Sum 2 and 2."},
                                {"role": "assistant", "content": "4"}, {"role": "user", "content": "Why?"}]
    # the cap goes only where the side route forwards it (`hermes.model` output_cap, as `main`): not to this endpoint
    assert body["model"] == "named-model" and "tools" not in body
    assert (text, model) == ("Fake title", "named-model")
