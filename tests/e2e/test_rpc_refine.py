"""`/refine` from the terminal UI through the real server, on a conversation this server process has not opened: main
cb97982de7 (#93918, #83455) made a reattached conversation refine from what is stored, where it had answered "Nothing
to refine yet". The review starts and what it saved arrives as the "💾 Self-improvement review: ..." notice."""

from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

SAVE = {"tool_calls": [{"name": "memory", "arguments": {"target": "user", "operations": [
    {"action": "add", "content": "Likes green tea."}]}}]}


def test_a_stored_conversation_refines_after_the_server_restarts(stdio: Any) -> None:
    first, log = stdio([{"text": "Noted."}, SAVE, {"text": "Saved."}])
    with (log.parent / "home" / "config.yaml").open("a") as config:
        config.write("auxiliary:\n  background_review:\n    enabled: false\n")
    first.call("session.follow", {"session": "tea"})
    first.call("turn.send", {"session": "tea", "request": "t-1", "text": "I like green tea.",
                             "create": {"source": "tui"}})
    assert first.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    peer, _log = stdio(None)   # a new server on the same home: the conversation is only stored
    peer.call("session.follow", {"session": "tea"})
    mark = len(peer.events)
    reply = peer.call("commands.run", {"session": "tea", "request": "r-1", "line": "/refine"})
    assert reply["output"] == ("⚗ Reviewing this conversation in the background — any memory/skill updates will be "
                               "reported when done.")
    notice = peer.until("notice", timeout=120, since=mark)["event"]
    assert notice["text"].startswith("💾 Self-improvement review: ")
