"""Incremental board reads across worker activity, board changes, and RPC restarts."""

import time
from contextlib import closing
from pathlib import Path

from tests.integration.test_rpc_settings import Client

from hermes.core.units import epoch_seconds
from hermes.store.kanban import open_board
from hermes.store.kanban_workflow import ClaimLock
from hermes.store.kanban_writes import BoardWriter


def test_board_events_seed_skip_heartbeats_and_resume_after_reconnect(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    with closing(open_board(home / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        now = epoch_seconds(time.time())
        old = writer.create("Historical", now, assignee="default")
        writer.complete_by_hand(old, now, summary="earlier")
        task = writer.create("Live work", now, assignee="default")
        claim = writer.claim(task, ClaimLock("test:1"), now)
        assert claim is not None
        with closing(Client(home)) as client:
            current = client.ok("kanban.events", {"board": "default"})
            assert not current["changed"] and current["notices"] == []
            writer.heartbeat(claim, now, note="working")
            pulse = client.ok("kanban.events", {"board": "default", "cursor": current["cursor"]})
            assert pulse["cursor"]["event"] > current["cursor"]["event"]
            assert not pulse["changed"] and pulse["notices"] == []
        writer.complete_by_hand(task, now, summary="done")
        with closing(Client(home)) as client:
            resumed = client.ok("kanban.events", {"board": "default", "cursor": pulse["cursor"]})
            assert resumed["changed"] and len(resumed["notices"]) == 1
            notice = resumed["notices"][0]
            assert notice["kind"] == "completed" and notice["task"] == task and notice["title"] == "Live work"
            replay = client.ok("kanban.events", {"board": "default", "cursor": resumed["cursor"]})
            assert not replay["changed"] and replay["notices"] == []
            stale = {**pulse["cursor"], "instance": "different profile"}
            reset = client.ok("kanban.events", {"board": "default", "cursor": stale})
            assert reset["changed"] and reset["notices"] == [] and reset["cursor"] == resumed["cursor"]


def test_board_events_drain_whole_pages_in_order(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    with closing(Client(home)) as client, closing(open_board(home / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        now = epoch_seconds(time.time())
        task = writer.create("Queued", now, assignee="default")
        start = client.ok("kanban.events", {"board": "default"})["cursor"]
        for i in range(200):
            writer.comment(task, "operator", f"Note {i}", now)
        writer.complete_by_hand(task, now, summary="processed")
        first = client.ok("kanban.events", {"board": "default", "cursor": start})
        assert first["changed"] and first["more"] and first["notices"] == []
        last = client.ok("kanban.events", {"board": "default", "cursor": first["cursor"]})
        assert not last["more"] and [item["task"] for item in last["notices"]] == [task]
