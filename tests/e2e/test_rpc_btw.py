"""`/btw` from the terminal UI through the real server: the side question is answered from a snapshot
of the conversation (its next request plus the question, no tools run, nothing stored) and the
answer arrives later as a notice in `main`'s terminal-UI form, `[btw "<question>"] <answer>`."""

from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_btw_answers_beside_the_conversation_and_stores_nothing(stdio: Any) -> None:
    peer, _log = stdio([{"text": "Hello there."}, {"text": "The sea is calm today."}])
    peer.call("session.follow", {"session": "aside"})
    peer.call("turn.send", {"session": "aside", "request": "a-1", "text": "hello", "create": {"source": "tui"}})
    assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
    usage = peer.call("commands.run", {"session": "aside", "request": "a-2", "line": "/btw"})
    assert usage["output"] == "/btw <question>"
    mark = len(peer.events)
    reply = peer.call("commands.run", {"session": "aside", "request": "a-3", "line": "/btw what is the sea like?"})
    assert reply["output"].startswith("btw btw_")
    assert reply["output"].endswith(" — answering from a conversation snapshot")
    notice = peer.until("notice", since=mark)["event"]
    assert notice["text"] == '[btw "what is the sea like?"] The sea is calm today.'
    messages = peer.call("sessions.messages", {"session": "aside"})["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]   # the side question left no trace
