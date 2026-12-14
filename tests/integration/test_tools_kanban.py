"""Real model calls on two profiles sharing a board and independent state/credentials."""

import json
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.core.ids import task_id
from hermes.core.units import epoch_seconds
from hermes.kanban.boards import Boards
from hermes.model import ToolCall
from hermes.store.kanban import open_board
from hermes.store.kanban_workflow import ClaimLock
from hermes.store.kanban_writes import BoardWriter, Claim
from hermes.tools import ConversationState, SurfaceContext, ToolContext, build_surface, run_tool


class Agent:
    def __init__(self, home: Path, claim: Claim | None = None, **extra: str):
        profile = Home.at(home)
        env = {"HERMES_HOME": str(home), "EXAMPLE_API_KEY": "synthetic-test-secret", **extra}
        if claim:
            env.update(
                HERMES_KANBAN_TASK=claim.task, HERMES_KANBAN_RUN_ID=str(claim.run), HERMES_KANBAN_CLAIM_LOCK=claim.lock
            )
        config = Config({"tools": {"tool_search": {"enabled": "off"}}})
        self.ctx = ToolContext(profile, home, env, config, "s-agent", "cli", ConversationState())
        self.surface = build_surface(SurfaceContext("cli", "model", "custom", False, config, env, ("kanban",)))

    def call(self, name: str, **args: Any) -> dict[str, Any]:
        outcome = run_tool(ToolCall("call", f"kanban_{name}", json.dumps(args)), self.surface, self.ctx).outcome
        return json.loads(outcome.content)

    def ok(self, name: str, **args: Any) -> dict[str, Any]:
        reply = self.call(name, **args)
        assert "error" not in reply, reply
        return reply


def test_platform_opt_in_and_child_scope(tmp_path: Path) -> None:
    config = Config({"platform_toolsets": {"cli": ["kanban"]}})
    for platform, enabled in (("desktop", True), ("telegram", False), ("cli", True)):
        surface = build_surface(SurfaceContext(platform, "model", "custom", False, config, {}))
        assert ("kanban_show" in surface.specs) == enabled
    assert not Agent(tmp_path, HERMES_DELEGATED_CHILD_CONTEXT="1").surface.specs
    assert len(Agent(tmp_path).surface.specs) == 15


def test_create_link_comment_and_redacted_handoffs(tmp_path: Path) -> None:
    agent = Agent(tmp_path)
    assert "kanban_list" in agent.ok("show")["hint"]
    title = "Investigate synthetic-test-secret"
    parent = agent.ok("create", title=title, assignee="Default")["task_id"]
    assert "error" in agent.call("complete", task_id=parent, summary="done", artfacts=["oops"])
    child = agent.ok("create", title="Ship", assignee="default")["task_id"]
    assert agent.ok("link", parent_id=parent, child_id=child)["gated"]
    assert "error" in agent.call("link", parent_id=child, child_id=parent)
    agent.ok("comment", task_id=parent, body="redact synthetic-test-secret")
    card = agent.ok("show", task_id=parent)
    assert "synthetic-test-secret" not in json.dumps(card)
    assert card["comments"][0]["author"] == "default"
    assert agent.ok("list", status="todo")["tasks"][0]["parents"] == [parent]
    assert "error" in agent.call("complete", task_id=parent, summary="done", created_cards=["t_phantom"])
    agent.ok(
        "complete",
        task_id=parent,
        summary="handed off",
        metadata={"api_key": "synthetic-test-secret"},
        created_cards=[child],
    )
    with closing(open_board(tmp_path / "kanban.db")) as store:
        blocked, completed = store.events(parent)[-2:]
        assert blocked.kind == "completion_blocked_hallucination" and blocked.payload["phantom_cards"] == ["t_phantom"]
        assert completed.kind == "completed" and completed.payload["verified_cards"] == [child]
    next_card = agent.ok("show", task_id=child)
    assert next_card["task"]["status"] == "ready"
    assert "handed off" in next_card["worker_context"]
    assert "synthetic-test-secret" not in json.dumps(next_card)
    assert agent.ok("block", task_id=child, reason="no parent", kind="dependency")["block_kind"] == "needs_input"
    assert agent.ok("unblock", task_id=child)["status"] == "ready"
    assert "error" in agent.call("schedule", task_id=child, until="bad timestamp")
    assert agent.ok("schedule", task_id=child, until="2000-01-01T13:00:00Z")["status"] == "scheduled"
    assert agent.ok("list", status="ready")["tasks"][0]["id"] == child


def test_ownership_review_changes_and_recovery(tmp_path: Path) -> None:
    reviewer = tmp_path / "profiles" / "reviewer"
    reviewer.mkdir(parents=True)
    (reviewer / "config.yaml").write_text("{}")
    agent = Agent(tmp_path)
    now = epoch_seconds(time.time())
    with closing(open_board(tmp_path / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        key = writer.create("Do the work", now, assignee="default")
        other = writer.create("Sibling", now, assignee="reviewer")
        claim = writer.claim(key, ClaimLock("host:1"), now)
        assert claim
        worker = Agent(tmp_path, claim)
        assert "kanban_list" not in worker.surface.specs
        assert "kanban_unblock" not in worker.surface.specs
        assert worker.ok("show")["task"]["id"] == key
        worker.ok("heartbeat", note="progress")
        assert "error" in worker.call("block", task_id=other, reason="not mine")
        assert "error" in agent.call("complete", task_id=key, summary="lost race")
        assert "error" in worker.call("request_review", summary="done", reviewer="missing")
        assert worker.ok("request_review", summary="done", reviewer="reviewer")["status"] == "review"
        first_review = writer.claim(key, ClaimLock("host:2"), now, review=True)
        assert first_review
        assert "error" in worker.call("complete", summary="stale")
        assert "error" in worker.call("comment", task_id=key, body="stale")
        refused = Agent(reviewer, first_review, HERMES_CRON_SESSION="1").call("complete", summary="cron")
        assert "a cron session cannot act for an inherited worker" in refused["error"]  # main 017661650c
        report = Agent(reviewer, first_review).ok("request_changes", reason="one more test")
        assert report["implementer"] == "default" and report["status"] == "ready"
        retry = writer.claim(key, ClaimLock("host:1"), now)
        assert retry
        Agent(tmp_path, retry).ok("request_review", summary="now tested")
        assert agent.ok("show", task_id=key)["task"]["assignee"] == "reviewer"
        second_review = writer.claim(key, ClaimLock("host:2"), now, review=True)
        assert second_review
        Agent(reviewer, second_review).ok("complete", summary="accepted")
        assert [(run.profile, run.outcome) for run in store.runs(key)] == [
            ("default", "review_requested"),
            ("reviewer", "changes_requested"),
            ("default", "review_requested"),
            ("reviewer", "completed"),
        ]


def test_artifact_preservation_retry_attachments_and_url_refusal(tmp_path: Path) -> None:
    boards = Boards.at(tmp_path, {})
    boards.create("ops", {})
    with closing(open_board(boards.database("ops", explicit=True))) as store:
        writer = BoardWriter(store.db)
        now = epoch_seconds(time.time())
        key = writer.create("report", now, assignee="default")
        claim = writer.claim(key, ClaimLock("host:1"), now)
        assert claim
        workspace = boards.workspaces("ops") / key
        workspace.mkdir(parents=True)
        writer.workspace(claim, workspace, None, now)
        worker = Agent(tmp_path, claim, HERMES_KANBAN_BOARD="ops")
        assert "error" in worker.call("complete", board="default", summary="wrong board")
        assert "error" in worker.call("attach_url", url="http://127.0.0.1:1/blocked")
        assert "error" in worker.call("attach", filename="report.md", content_base64="!!!")
        worker.ok("attach", filename="../../.report.md", content_base64="YWJj")
        first = worker.ok("attachments")["attachments"][0]
        folder = boards.attachments("ops") / task_id(key)
        assert Path(first["stored_path"]) == folder / "report.md"
        path = workspace / "report.md"
        path.write_text("new check")
        assert "error" in worker.call("complete", summary="finished", artifacts=[str(path), str(workspace / "missing")])
        assert len(list(folder.iterdir())) == 1
        assert worker.ok("show")["task"]["status"] == "running"
        reply = worker.ok("complete", summary="finished", artifacts=[str(path)])
        stored = [Path(a["stored_path"]) for a in reply["attachments"]]
        assert [f.read_text() for f in stored] == ["abc", "new check"]
        assert store.runs(key)[0].metadata["artifacts"] == [str(stored[1])]


def test_chat_notification_cursor_retries_wake_without_repeating_ping(tmp_path: Path) -> None:
    from hermes.store import open_state
    from hermes.store.kanban_notifications import Subscriptions
    from hermes.store.routes import Peer, Routes

    home = tmp_path / "profiles" / "agent"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("{}")
    with closing(open_state(home)) as db:

        def seed(conn):
            conn.execute("INSERT INTO sessions(id,source,started_at) VALUES('s-agent','loopback',1)")

        db.write(seed)
        origin = dict(platform="loopback", chat_id="chat", thread_id="one", chat_type="group", user_id="u1")
        assert Routes(db).stamp(
            "s-agent", Peer("loopback", "origin", "chat", "group", "one", "u1", None, json.dumps(origin))
        )
    agent = Agent(home)
    parent = agent.ok("create", title="notify", assignee="default")
    assert parent["subscribed"] is True
    tid = task_id(parent["task_id"])
    with closing(open_board(tmp_path / "kanban.db")) as store:
        subs = Subscriptions(store.db)
        (route,) = subs.subscriptions(tid)
        assert route.target.notifier_profile == "agent" and route.target.delivery_mode == "notify+wake"
        assert route.target.thread_id == "one" and route.target.user_id == "u1"
        assert not subs.pending("agent")
        writer = BoardWriter(store.db)
        now = epoch_seconds(time.time())
        child = writer.create("inherited", now, parents=[tid])
        assert subs.subscriptions(child)[0].target == route.target
        agent.ok("complete", task_id=tid, summary="closed")
        assert not subs.pending("default", legacy=True)
        (notice,) = subs.pending("agent")
        assert notice.event.kind == "completed" and notice.title == "notify"
        assert subs.reserve(notice) and not subs.reserve(notice)
        subs.acknowledge_ping(notice)
        subs.retry(notice)
        (retry,) = subs.pending("agent")
        assert retry.sub.last_ping_event_id == retry.event.id and retry.sub.last_event_id == route.last_event_id
        assert subs.reserve(retry)
        assert not subs.pending("agent")
        assert subs.purge(int(time.time() + 100)) == 1 and subs.subscriptions(child)
