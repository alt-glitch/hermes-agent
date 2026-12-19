"""`/steer <prompt>` with no turn running, from the terminal UI through the real server: `main`'s terminal UI sends
the prompt as the next turn (`tui_gateway` `_cmd_steer`, "No agent running; sent as next turn: ..."). The rewrite's
terminal UI sends a command on a conversation not stored yet without a session (apps/tui/src/run/app.ts
`forwarded.run`), and a client may pass a draft's `create`; the steer must start the turn either way."""

from typing import Any

from tests.e2e import test_rpc_conversation as conversation
from tests.integration.waiting import until

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_an_idle_steer_as_the_first_line_starts_the_conversation(stdio: Any) -> None:
    peer, _log = stdio([{"text": "Kept it short."}])
    reply = peer.call("commands.run", {"request": "s-1", "line": "/steer keep it short"})
    assert reply["output"] == "No agent running; sent as next turn: keep it short"
    started = reply["session"]
    assert started
    # the turn may end before a follow could see it: read what it stored
    def roles() -> list[str]:   # `not_found` until the turn stores its first row
        ident = peer.request("sessions.messages", {"session": started})
        peer.pump(lambda: ident in peer.replies)
        reply = peer.replies.pop(ident)
        return [m["role"] for m in reply["result"]["messages"]] if "result" in reply else []

    until(lambda: roles() == ["user", "assistant"], timeout=60, why="the steer never ran as a turn")


def test_an_idle_steer_on_a_draft_with_its_create_runs_there(stdio: Any) -> None:
    peer, _log = stdio([{"text": "Kept it short."}])
    peer.call("session.follow", {"session": "draft-1"})
    reply = peer.call("commands.run", {"session": "draft-1", "request": "s-1", "line": "/steer keep it short",
                                       "create": {"source": "tui"}})
    assert reply["output"] == "No agent running; sent as next turn: keep it short"
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    messages = peer.call("sessions.messages", {"session": "draft-1"})["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
