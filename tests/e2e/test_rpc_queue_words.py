"""`/stop` and `/queue` typed on the desktop or the terminal UI, through the real server (`python -m hermes.rpc
--stdio`) with `tests/e2e/fake_provider.py` as the model.

`/stop` is a person's Stop (harness 33, the lead's 2026-12-13 decision): what was queued is held, not run, until
the person releases it (the terminal UI's held strip, the desktop's Paused panel: `turn.resume`). It stops the
turn running when the command arrived, by its id (harness 24), never one that starts after it.

`/queue` keeps `main`'s terminal UI grammar (ui-tui/src/app/queueSlash.ts `planQueueSlash`): bare or `list`
lists, `clear` drops everything waiting, `rm N` drops one, `edit`/`move` on a row the server holds answer
`main`'s gatewayFifo words, a verb is a verb only in its exact form and anything else is a prompt."""

import threading
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _started(peer: Any) -> list[str]:
    return [e["event"]["request"] for e in peer.events if e["event"]["kind"] == "turn.started"]


def _queue(peer: Any) -> dict[str, Any]:
    return [e["event"] for e in peer.events if e["event"]["kind"] == "queue.changed"][-1]


def _run(peer: Any, session: str, request: str, line: str) -> str:
    return peer.call("commands.run", {"session": session, "request": request, "line": line})["output"]


def test_stop_holds_what_was_queued_until_it_is_released(stdio: Any) -> None:
    held = threading.Event()
    try:
        peer, _log = stdio([{"text": "First, never finished.", "until": held}, {"text": "Second answer."},
                            {"text": "Third answer."}])
        peer.call("session.follow", {"session": "q"})
        first = peer.call("turn.send", {"session": "q", "request": "a", "text": "first", "create": {"source": "tui"}})
        peer.until("turn.started")
        assert peer.call("turn.send", {"session": "q", "request": "b", "text": "second"})["status"] == "queued"
        assert peer.call("turn.send", {"session": "q", "request": "c", "text": "third"})["status"] == "queued"
        assert _run(peer, "q", "s-1", "/stop").startswith("  ⚡ Interrupting agent...")
        finished = peer.until("turn.finished", since=0)["event"]
        assert finished["outcome"] == "interrupted" and finished["turn"] == first["turn"]
        peer.call("ping", {})
        assert _started(peer) == ["a"]                     # nothing queued ran after the person's /stop
        waiting = _queue(peer)
        assert waiting["held"] and [(q["request"], q["held"]) for q in waiting["queue"]] == [("b", True),
                                                                                            ("c", True)]
        assert _run(peer, "q", "s-2", "/queue") == ("Queue (2 pending):\n  1. second (on hold)\n"
                                                    "  2. third (on hold)")
        mark = len(peer.events)
        assert peer.call("turn.resume", {"session": "q"})["turn"] is not None
        peer.pump(lambda: [e["event"]["outcome"] for e in peer.events[mark:]
                           if e["event"]["kind"] == "turn.finished"] == ["answered", "answered"], timeout=60)
        assert _started(peer) == ["a", "b", "c"]
    finally:
        held.set()


def test_queue_words_list_remove_and_clear_what_the_server_holds(stdio: Any) -> None:
    held = threading.Event()
    try:
        peer, _log = stdio([{"text": "Busy.", "until": held}, {"text": "After."}])
        peer.call("session.follow", {"session": "w"})
        peer.call("turn.send", {"session": "w", "request": "a", "text": "first", "create": {"source": "tui"}})
        peer.until("turn.started")
        assert _run(peer, "w", "r-1", "/queue") == ("Queue is empty.  Usage: /queue <prompt> | /queue list | "
                                                     "/queue edit N <prompt> | /queue rm N | /queue move FROM TO | "
                                                     "/queue clear")
        # Not verbs: a verb with words after it that are no item number is a prompt, queued as typed.
        assert _run(peer, "w", "r-2", "/queue clear the cache") == ""
        assert _run(peer, "w", "r-3", "/queue list my files") == ""
        assert _run(peer, "w", "r-4", "/queue rm the logs") == ""
        assert _run(peer, "w", "r-5", "/queue add list") == ""
        huge = "9" * 5000   # no item number (main's indexToken: not a safe integer): a prompt, never a crash
        assert _run(peer, "w", "r-5b", f"/queue rm {huge}") == ""
        peer.call("ping", {})
        assert [q["text"] for q in _queue(peer)["queue"]] == ["clear the cache", "list my files", "rm the logs",
                                                             "list", f"rm {huge}"]
        assert _run(peer, "w", "r-5c", "/queue rm 5") == f"Removed queue item 5: rm {'9' * 77}…"
        assert _run(peer, "w", "r-6", "/q ls") == ("Queue (4 pending):\n  1. clear the cache\n  2. list my files\n"
                                                   "  3. rm the logs\n  4. list")
        assert _run(peer, "w", "r-7", "/queue rm 2") == "Removed queue item 2: list my files"
        assert _run(peer, "w", "r-8", "/queue rm 9") == "Queue item 9 not found. Current size: 3"
        assert _run(peer, "w", "r-9", "/queue rm") == "Usage: /queue rm <number>"
        gateway_fifo = "The gateway runs queued prompts in the order they were sent; edit or remove one instead."
        assert _run(peer, "w", "r-10", "/queue edit 1 something else") == gateway_fifo
        assert _run(peer, "w", "r-11", "/queue move 1 2") == gateway_fifo
        assert _run(peer, "w", "r-12", "/queue edit 7 x") == "Queue item 7 not found. Current size: 3"
        assert _run(peer, "w", "r-13", "/queue move 1 7") == "Queue move out of range. Current size: 3"
        assert _run(peer, "w", "r-14", "/queue add") == "Usage: /queue add <prompt>"
        peer.call("ping", {})
        assert [q["text"] for q in _queue(peer)["queue"]] == ["clear the cache", "rm the logs", "list"]
        assert _run(peer, "w", "r-15", "/queue clear") == "Cleared 3 queued prompts."
        peer.call("ping", {})
        assert _queue(peer)["queue"] == []
        assert _run(peer, "w", "r-16", "/queue clear") == "Cleared 0 queued prompts."
        assert _started(peer) == ["a"]
    finally:
        held.set()
