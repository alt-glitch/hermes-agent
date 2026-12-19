"""`rollback.restore` while a turn runs, through the real server (`python -m hermes.rpc --stdio`) with
`tests/e2e/fake_provider.py` as the model.

main (tui_gateway/methods_tools.py `rollback.restore`): one file only touches the disk, so it is put back at once;
a whole-folder restore may take the conversation back, so it is refused mid-turn (4009, "session busy") with
nothing changed. Both sides of the comparison between turns are
tests/differential/test_slash_terminal_vs_main.py::test_rollback_restore_answers_as_mains_server."""

import threading
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_one_file_comes_back_during_a_turn_and_the_whole_folder_waits(world: Any, stdio: Any,
                                                                       tmp_path: Path) -> None:
    work = tmp_path / "project"
    work.mkdir()
    (work / "notes.txt").write_text("first\n")
    (work / "plan.txt").write_text("keep\n")
    held = threading.Event()
    try:
        write = [{"name": "write_file", "arguments": {"path": str(work / "notes.txt"), "content": "second\n"}},
                 {"name": "write_file", "arguments": {"path": str(work / "plan.txt"), "content": "changed\n"}}]
        read = [{"name": "read_file", "arguments": {"path": str(work / name)}} for name in ("notes.txt", "plan.txt")]
        home, _log = world([{"tool_calls": read}, {"tool_calls": write}, {"text": "Rewrote them."},
                            {"text": "Still going.", "until": held}])
        with (home / "config.yaml").open("a") as config:
            config.write("checkpoints:\n  enabled: true\n")
        peer, _ = stdio(None)
        peer.call("session.follow", {"session": "r"})
        peer.call("turn.send", {"session": "r", "request": "t-1", "text": "rewrite them",
                                "create": {"source": "tui", "cwd": str(work)}})
        assert peer.until("turn.finished", since=0)["event"]["outcome"] == "answered"
        assert (work / "plan.txt").read_text() == "changed\n"
        target = peer.call("rollback.list", {"session": "r"})["checkpoints"][0]["hash"]
        peer.call("turn.send", {"session": "r", "request": "t-2", "text": "keep going"})
        peer.until("turn.started")
        whole = peer.request("rollback.restore", {"session": "r", "hash": target})
        peer.pump(lambda: whole in peer.replies)
        assert peer.replies.pop(whole)["error"]["data"]["kind"] == "busy"
        assert (work / "plan.txt").read_text() == "changed\n"                  # nothing changed
        one = peer.call("rollback.restore", {"session": "r", "hash": target, "file_path": "notes.txt"})
        assert (one["success"], one["file"], one["history_removed"]) == (True, "notes.txt", 0)
        assert (work / "notes.txt").read_text() == "first\n"
        assert (work / "plan.txt").read_text() == "changed\n"
        assert not any(e["event"]["kind"] == "history.rewound" for e in peer.events)
        (tmp_path / "outside.txt").write_text("mine\n")
        for escape in ("../outside.txt", str(tmp_path / "outside.txt")):   # a client's path never leaves the folder
            refused = peer.call("rollback.restore", {"session": "r", "hash": target, "file_path": escape})
            assert refused["success"] is False and refused["error"], escape
        assert (tmp_path / "outside.txt").read_text() == "mine\n"
        held.set()
        assert peer.until("turn.finished")["event"]["outcome"] == "answered"
        mark = len(peer.events)
        whole_again = peer.call("rollback.restore", {"session": "r", "hash": target})
        assert whole_again["success"] and (work / "plan.txt").read_text() == "keep\n"
        assert whole_again["history_removed"] == len(peer.until("history.rewound", since=mark)["event"]["removed"])
    finally:
        held.set()
