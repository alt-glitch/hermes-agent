"""`BoardWriter` on a real `kanban.db`: each write a person, the dispatcher or a claim holder makes, read
back the way every board UI reads it (`KanbanStore`, and `main`'s own tables).

Some boards are shared with `main`'s dispatcher, which writes rows this build never writes itself (a
claim taken from review, a sticky breaker trip, a link added without demoting its child): those are
written here as `main` writes them, straight into the file."""

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.core.ids import TaskId
from hermes.core.units import EpochSeconds, Seconds
from hermes.store.kanban import KanbanStore, TaskStatus, open_board
from hermes.store.kanban_workflow import ClaimLock, Directory, Goal, ModelPin, Start, Worktree
from hermes.store.kanban_writes import (
    BLOCK_RECURRENCE_LIMIT,
    REVIEW_APPROVED,
    BoardWriter,
    Claim,
    ClaimLost,
    GraphRefused,
    KanbanRefused,
    MoveRefused,
    UnknownTask,
    Verdict,
    claim_of,
)

S = TaskStatus
T0 = EpochSeconds(1_800_000_000)
LOCK = ClaimLock("host:1")


class Board:
    """One board file, its reader, and its writer."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.store: KanbanStore = open_board(path)
        self.writer = BoardWriter(self.store.db)

    def status(self, task: TaskId) -> str:
        found = self.store.task(task)
        assert found is not None
        return found.status

    def kinds(self, task: TaskId) -> list[str]:
        return [e.kind for e in self.store.events(task)]

    def last(self, task: TaskId, kind: str) -> object:
        return [e.payload for e in self.store.events(task) if e.kind == kind][-1]

    def main_writes(self, sql: str, args: tuple[object, ...] = ()) -> None:
        """`main`'s process writing the same file (its own connection, its own transaction)."""
        with sqlite3.connect(self.path, isolation_level=None) as conn:
            conn.execute(sql, args)

    def claimed(self, title: str = "work", **kwargs: object) -> tuple[TaskId, Claim]:
        task = self.writer.create(title, T0, assignee="w1", **kwargs)  # type: ignore[arg-type]
        claim = self.writer.claim(task, LOCK, T0)
        assert claim is not None
        return task, claim

    def main_claims_review(self, task: TaskId, payload: str | None = None) -> None:
        """`main`'s `claim_review_task`: review -> running, one run, a `claimed` event naming review."""
        with sqlite3.connect(self.path, isolation_level=None) as conn:
            conn.execute("BEGIN IMMEDIATE")
            run = conn.execute("INSERT INTO task_runs (task_id, profile, status, claim_lock, claim_expires, "
                               "started_at) VALUES (?, 'w1', 'running', 'main:9', ?, ?)",
                               (task, int(T0) + 900, int(T0))).lastrowid
            conn.execute("UPDATE tasks SET status = 'running', claim_lock = 'main:9', claim_expires = ?, "
                         "current_run_id = ? WHERE id = ?", (int(T0) + 900, run, task))
            body = payload if payload is not None else json.dumps({"lock": "main:9", "source_status": "review"})
            conn.execute("INSERT INTO task_events (task_id, run_id, kind, payload, created_at) "
                         "VALUES (?, ?, 'claimed', ?, ?)", (task, run, body, int(T0)))
            conn.execute("COMMIT")


@pytest.fixture
def board(tmp_path: Path) -> Iterator[Board]:
    made = Board(tmp_path / "kanban.db")
    yield made
    made.store.close()


# --- people: create, link, comment, assign ------------------------------------------------------


def test_a_new_task_is_stored_with_what_it_was_made_with(board: Board) -> None:
    w = board.writer
    parent = w.create("parent", T0, tenant="acme")
    task = w.create("  child  ", T0, body="b", assignee="w1", created_by="ann", priority=3, parents=[parent, parent],
                    idempotency_key="k1", max_runtime=Seconds(60), max_retries=4, skills=["a", "b"],
                    workspace=Worktree(Path("/w"), "feat"), pin=ModelPin("m", "p"), goal=Goal(7),
                    completion_contract="tests pass")
    row = board.store.task(task)
    assert row is not None
    assert (row.title, row.status, row.tenant, row.priority, row.created_at) == ("child", "todo", "acme", 3, int(T0))
    assert (row.workspace_kind, row.workspace_path, row.branch_name) == ("worktree", "/w", "feat")
    assert (row.skills, row.model_override, row.provider_override, row.goal_mode, row.goal_max_turns) == (
        ("a", "b"), "m", "p", True, 7)
    assert (row.max_runtime_seconds, row.max_retries, row.completion_contract) == (60, 4, "tests pass")
    assert board.store.links() == [type(board.store.links()[0])(parent, task)]
    created = board.last(task, "created")
    assert isinstance(created, dict) and created["parents"] == [parent] and created["skills"] == ["a", "b"]
    assert board.last(task, "dependency_wait") == {"reason": "parent_not_done", "parent": parent}
    assert w.create("again", T0, idempotency_key="k1") == task  # the same key: the task it made
    w.archive(task, T0)
    assert w.create("again", T0, idempotency_key="k1") != task  # an archived one is not reused


def test_where_a_new_task_starts(board: Board) -> None:
    w = board.writer
    plain = w.create("plain", T0, workspace=Directory(Path("/d")))
    assert board.status(plain) == "ready"
    assert board.store.task(plain).workspace_kind == "dir"  # type: ignore[union-attr]
    assert board.status(w.create("t", T0, start=Start.TRIAGE)) == "triage"
    parked = w.create("b", T0, start=Start.BLOCKED, created_by="ann")
    assert board.status(parked) == "blocked"
    assert board.last(parked, "blocked") == {"reason": "initial_status", "status": "blocked", "actor": "ann"}
    anon = w.create("b2", T0, start=Start.BLOCKED)
    assert board.last(anon, "blocked")["actor"] == "user"  # type: ignore[index]
    worktree = w.create("wt", T0, workspace=Worktree(), skills=[])
    row = board.store.task(worktree)
    assert row is not None and (row.workspace_path, row.branch_name, row.skills) == (None, None, ())
    with pytest.raises(KanbanRefused):
        w.create("   ", T0)
    with pytest.raises(UnknownTask):
        w.create("orphan", T0, parents=[TaskId("t_missing")])
    assert len(board.store.tasks()) == 5  # nothing written by a refusal


def test_links_refuse_self_cycles_unknown_tasks_and_running_children(board: Board) -> None:
    w = board.writer
    a, b, c = (w.create(n, T0) for n in "abc")
    with pytest.raises(GraphRefused):
        w.link(a, a, T0)
    with pytest.raises(UnknownTask):
        w.link(a, TaskId("t_nope"), T0)
    assert w.link(a, b, T0) is True  # b was ready: it waits for a now
    assert board.status(b) == "todo"
    assert board.last(b, "dependency_wait") == {"reason": "parent_not_done", "demoted": True, "parent": a}
    assert w.link(b, c, T0) is True
    d = w.create("d", T0, parents=[a])
    assert w.link(d, c, T0) is False  # c already waits: nothing to demote
    with pytest.raises(GraphRefused):
        w.link(c, a, T0)
    top = w.create("top", T0)
    assert w.link(top, a, T0) is True  # a -> b -> c and a -> d -> c: the cycle walk meets c twice
    running, _ = board.claimed("busy")
    with pytest.raises(GraphRefused):
        w.link(a, running, T0)
    assert w.unlink(b, c, T0) is True
    assert w.unlink(b, c, T0) is False
    assert "unlinked" in board.kinds(c)
    assert board.status(c) == "todo"  # d is still open


def test_linking_under_a_done_parent_leaves_the_child_ready(board: Board) -> None:
    w = board.writer
    done = w.create("done", T0)
    assert w.complete_by_hand(done, T0, result="ok") is Verdict.DONE
    child = w.create("child", T0)
    assert w.link(done, child, T0) is False
    assert board.status(child) == "ready"


def test_unlinking_the_last_open_parent_releases_the_child(board: Board) -> None:
    w = board.writer
    parent = w.create("p", T0)
    child = w.create("c", T0, parents=[parent])
    assert w.unlink(parent, child, T0) is True
    assert board.status(child) == "ready"
    assert board.kinds(child)[-1] == "promoted"


def test_comments_need_a_body_an_author_and_a_task(board: Board) -> None:
    w = board.writer
    task = w.create("t", T0)
    with pytest.raises(KanbanRefused):
        w.comment(task, "ann", "  ", T0)
    with pytest.raises(KanbanRefused):
        w.comment(task, " ", "hi", T0)
    with pytest.raises(UnknownTask):
        w.comment(TaskId("t_nope"), "ann", "hi", T0)
    w.comment(task, " ann ", " hello ", T0)
    [said] = board.store.comments(task)
    assert (said.author, said.body, said.created_at) == ("ann", "hello", int(T0))


def test_assigning_a_new_profile_starts_a_fresh_failure_streak(board: Board) -> None:
    w = board.writer
    task, _claim = board.claimed()
    with pytest.raises(MoveRefused):
        w.assign(task, "w2", T0)  # it runs under its claim
    w.fail(task, "crashed", "boom", T0, limit=5)
    assert board.store.task(task).consecutive_failures == 1  # type: ignore[union-attr]
    assert w.assign(task, "w1", T0) is True  # the same profile: the streak stands
    assert board.store.task(task).consecutive_failures == 1  # type: ignore[union-attr]
    assert w.assign(task, "w2", T0) is True
    row = board.store.task(task)
    assert row is not None and (row.assignee, row.consecutive_failures, row.last_failure_error) == ("w2", 0, None)
    assert board.last(task, "assigned") == {"assignee": "w2", "from": "w1"}
    assert w.assign(TaskId("t_nope"), "w1", T0) is False


# --- a person completes, blocks, unblocks, moves, archives ----------------------------------------


def test_completing_by_hand_needs_evidence_closed_parents_and_no_live_worker(board: Board) -> None:
    w = board.writer
    parent = w.create("p", T0)
    child = w.create("c", T0, parents=[parent])
    assert w.complete_by_hand(child, T0, result="r") is Verdict.PARENTS_OPEN
    assert w.complete_by_hand(TaskId("t_nope"), T0, result="r") is Verdict.REFUSED
    assert w.complete_by_hand(w.create("t", T0, start=Start.TRIAGE), T0, result="r") is Verdict.REFUSED
    assert w.complete_by_hand(parent, T0, result="  ", summary=None) is Verdict.EMPTY
    assert board.last(parent, "completion_blocked_empty_result") == {"result_preview": None, "summary_preview": None}
    task, claim = board.claimed()
    w.adopt(claim, 4242, "fp", T0)
    assert w.complete_by_hand(task, T0, result="r", worker_alive=lambda pid, fp: (pid, fp) == (4242, "fp")) \
        is Verdict.LIVE
    assert board.status(task) == "running"
    assert w.complete_by_hand(task, T0, summary="first line\nsecond", metadata={"artifacts": [" a.txt ", "", 3]},
                              worker_alive=lambda pid, fp: True, force=True) is Verdict.DONE
    row = board.store.task(task)
    assert row is not None and (row.status, row.claim_lock, row.worker_pid, row.completed_at) == (
        "done", None, None, int(T0))
    [run] = board.store.runs(task)
    assert (run.status, run.outcome, run.summary, run.ended_at) == ("done", "completed", "first line\nsecond", int(T0))
    assert board.last(task, "completed") == {"result_len": 0, "summary": "first line", "artifacts": ["a.txt"]}


def test_a_never_claimed_completion_keeps_its_handoff_in_a_run(board: Board) -> None:
    w = board.writer
    plain = w.create("plain", T0)
    assert w.complete_by_hand(plain, T0, result="the result", metadata={"artifacts": "not a list"}) is Verdict.DONE
    [run] = board.store.runs(plain)
    assert (run.started_at, run.ended_at, run.summary, run.metadata) == (
        int(T0), int(T0), "the result", {"artifacts": "not a list"})
    assert board.last(plain, "completed") == {"result_len": 10, "summary": "the result"}
    stored = w.create("stored", T0)
    board.main_writes("UPDATE tasks SET result = 'kept' WHERE id = ?", (stored,))
    assert w.complete_by_hand(stored, T0) is Verdict.DONE  # the stored result is the evidence
    assert board.store.runs(stored) == []  # nothing new to hand off


def test_approving_a_review_needs_no_evidence(board: Board) -> None:
    w = board.writer
    task = w.create("t", T0)
    assert w.move_by_hand(task, S.REVIEW, T0) == "review"
    assert w.complete_by_hand(task, T0) is Verdict.DONE
    [run] = board.store.runs(task)
    assert (run.summary, run.metadata) == (REVIEW_APPROVED, {"source_status": "review", "approval": "manual"})
    assert board.last(task, "completed") == {"result_len": 0, "summary": REVIEW_APPROVED}
    noted = w.create("n", T0)
    w.move_by_hand(noted, S.REVIEW, T0)
    assert w.complete_by_hand(noted, T0, summary="looks good") is Verdict.DONE
    assert board.store.runs(noted)[0].summary == "looks good"


def test_blocking_by_hand_counts_recurrences_and_sends_a_loop_to_triage(board: Board) -> None:
    w = board.writer
    with pytest.raises(KanbanRefused):
        w.block_by_hand(TaskId("t_x"), "r", "sideways", T0)
    assert w.block_by_hand(TaskId("t_nope"), "r", None, T0) is False
    task = w.create("t", T0)
    assert w.block_by_hand(task, "need a key", "needs_input", T0) is True
    assert board.status(task) == "blocked"
    assert board.last(task, "blocked") == {"reason": "need a key", "kind": "needs_input", "recurrences": 1,
                                           "source_status": "ready"}
    [run] = board.store.runs(task)  # a never-claimed block keeps its reason in a run
    assert (run.outcome, run.summary) == ("blocked", "need a key")
    assert w.block_by_hand(task, "again", "transient", T0) is False  # already blocked and typed
    assert w.unblock(task, T0) is True
    assert board.status(task) == "ready"
    assert w.block_by_hand(task, None, "needs_input", T0) is True
    assert board.status(task) == "triage"
    assert board.last(task, "block_loop_detected") == {"reason": None, "kind": "needs_input", "recurrences": 2,
                                                       "source_status": "ready", "limit": BLOCK_RECURRENCE_LIMIT}
    assert len(board.store.runs(task)) == 1  # no reason: no run synthesized
    assert w.block_by_hand(task, "r", None, T0) is False  # triage is not blockable


def test_a_dependency_block_waits_for_its_parent_or_becomes_a_question(board: Board) -> None:
    w = board.writer
    parent = w.create("p", T0)
    child = w.create("c", T0)
    board.main_writes("INSERT INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent, child))
    assert w.block_by_hand(child, "wait for p", "dependency", T0) is True
    assert board.status(child) == "todo"
    assert board.last(child, "dependency_wait") == {"reason": "wait for p", "kind": "dependency",
                                                    "source_status": "ready"}
    lone = w.create("lone", T0)
    assert w.block_by_hand(lone, "wait", "dependency", T0) is True
    assert board.status(lone) == "blocked"
    assert board.last(lone, "blocked") == {"reason": "wait", "kind": "needs_input", "recurrences": 1,
                                           "source_status": "ready", "requested_kind": "dependency",
                                           "rekind_reason": "no_open_parent"}


def test_an_untyped_breaker_block_is_classified_in_place(board: Board) -> None:
    w = board.writer
    task, _claim = board.claimed(max_retries=1)
    assert w.fail(task, "crashed", "boom", T0) == "blocked"
    assert w.block_by_hand(task, "why", None, T0) is False  # no kind given: nothing to classify
    assert w.block_by_hand(task, "why", "capability", T0) is True
    row = board.store.task(task)
    assert row is not None and (row.block_kind, row.block_recurrences) == ("capability", 1)
    assert board.last(task, "blocked") == {"kind": "capability", "reason": "why", "classified_in_place": True}
    held, _ = board.claimed("held")
    board.main_writes("UPDATE tasks SET status = 'blocked' WHERE id = ?", (held,))  # a run still open
    assert w.block_by_hand(held, "why", "capability", T0) is False


def test_blocking_a_running_task_ends_its_run(board: Board) -> None:
    w = board.writer
    task, _claim = board.claimed()
    assert w.block_by_hand(task, "stuck", "transient", T0) is True
    [run] = board.store.runs(task)
    assert (run.status, run.summary, run.ended_at) == ("blocked", "stuck", int(T0))
    assert board.store.task(task).claim_lock is None  # type: ignore[union-attr]


def test_unblocking_goes_back_where_the_task_left_off(board: Board) -> None:
    w = board.writer
    assert w.unblock(TaskId("t_nope"), T0) is False
    assert w.unblock(w.create("ready", T0), T0) is False
    task = w.create("t", T0)
    w.block_by_hand(task, "r", "transient", T0)
    assert w.unblock(task, T0) is True
    assert board.last(task, "unblocked") is None  # plain: back to ready
    parent = w.create("p", T0)
    gated = w.create("g", T0)
    w.block_by_hand(gated, "r", "transient", T0)
    board.main_writes("INSERT INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent, gated))
    assert w.unblock(gated, T0) is True
    assert board.status(gated) == "todo"
    assert board.last(gated, "unblocked") == {"status": "todo", "resume_status": "ready"}


def test_a_task_claimed_from_review_goes_back_to_review(board: Board) -> None:
    """`main`'s dispatcher claims review cards for a reviewer; this build's writes put them back there."""
    w = board.writer
    task = w.create("t", T0, assignee="w1")
    w.move_by_hand(task, S.REVIEW, T0)
    board.main_claims_review(task)
    assert w.reclaim(task, None, T0) is True
    assert board.status(task) == "review"
    assert board.last(task, "reclaimed") == {"manual": True, "reason": None, "prev_lock": "main:9",
                                             "retry_status": "review"}
    board.main_claims_review(task)
    assert w.fail(task, "crashed", "boom", T0, limit=5) == "review"
    board.main_claims_review(task)
    assert w.block_by_hand(task, "r", "transient", T0) is True
    assert board.last(task, "blocked")["source_status"] == "review"  # type: ignore[index]
    assert w.unblock(task, T0) is True
    assert board.status(task) == "review"
    assert board.last(task, "unblocked") == {"status": "review", "resume_status": "review"}


def test_a_review_claim_whose_parent_reopened_waits_in_todo_then_returns_to_review(board: Board) -> None:
    w = board.writer
    parent = w.create("p", T0)
    w.complete_by_hand(parent, T0, result="ok")
    task = w.create("t", T0, assignee="w1", parents=[parent])
    w.move_by_hand(task, S.REVIEW, T0)
    board.main_claims_review(task)
    w.move_by_hand(parent, S.TODO, T0)  # reopened under a running child
    assert w.fail(task, "crashed", "boom", T0, limit=5) == "todo"
    board.main_claims_review(task)
    w.block_by_hand(task, "wait for p", "dependency", T0)
    assert board.status(task) == "todo"
    assert w.complete_by_hand(parent, T0, result="ok again") is Verdict.DONE
    assert board.status(task) == "review"  # the newest lifecycle event said it came from review
    assert board.last(task, "promoted") == {"status": "review"}


def test_odd_event_payloads_main_wrote_read_as_nothing(board: Board) -> None:
    w = board.writer
    task = w.create("t", T0, assignee="w1")
    w.move_by_hand(task, S.REVIEW, T0)
    board.main_claims_review(task, payload="{not json")
    assert w.reclaim(task, "gone", T0) is True
    assert board.status(task) == "ready"  # an unreadable claim is not one from review
    for payload in ("[1, 2]", "{broken"):
        blocked = w.create("b", T0)
        w.block_by_hand(blocked, "r", "transient", T0)
        board.main_writes("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?, 'status', ?, ?)",
                          (blocked, payload, int(T0)))
        assert w.unblock(blocked, T0) is True
        assert board.status(blocked) == "ready"


def test_moving_by_hand_follows_mains_matrix(board: Board) -> None:
    w = board.writer
    task = w.create("t", T0)
    with pytest.raises(MoveRefused):
        w.move_by_hand(task, S.READY, T0)  # where it already is
    assert w.move_by_hand(task, S.TODO, T0) == "ready"  # no parent keeps it waiting
    assert board.kinds(task) == ["created"]
    parent = w.create("p", T0)
    child = w.create("c", T0, parents=[parent])
    with pytest.raises(MoveRefused):
        w.move_by_hand(child, S.READY, T0)
    assert w.move_by_hand(child, S.TRIAGE, T0) == "triage"
    assert w.move_by_hand(child, S.TODO, T0) == "todo"
    # main writes no event for a move by hand; this build's names the column asked for and the one taken
    # (contracts/intended/REASONS.md: kanban.move lands where its parents put it)
    assert board.last(child, "status") == {"status": "todo", "requested_status": "todo", "manual": True}
    done = w.create("d", T0)
    w.complete_by_hand(done, T0, result="r")
    with pytest.raises(MoveRefused):
        w.move_by_hand(done, S.REVIEW, T0)
    with pytest.raises(UnknownTask):
        w.move_by_hand(TaskId("t_nope"), S.TODO, T0)
    running, _ = board.claimed()
    assert w.move_by_hand(running, S.TRIAGE, T0) == "triage"
    [run] = board.store.runs(running)
    assert (run.outcome, run.error) == ("reclaimed", "moved by hand")
    assert board.store.task(running).claim_lock is None  # type: ignore[union-attr]


def test_archiving_ends_a_run_and_only_an_archived_task_is_deleted(board: Board) -> None:
    w = board.writer
    assert w.archive(TaskId("t_nope"), T0) is False
    task, _claim = board.claimed()
    other = w.create("o", T0, parents=[task])
    w.comment(task, "ann", "hi", T0)
    assert w.delete_archived(task, T0) is False  # archive first
    assert w.delete_archived(TaskId("t_nope"), T0) is False
    assert w.archive(task, T0) is True
    assert w.archive(task, T0) is False
    [run] = board.store.runs(task)
    assert (run.status, run.summary) == ("reclaimed", "task archived with run still active")
    assert board.status(other) == "ready"  # an archived parent releases its child
    assert board.store.tasks() == [board.store.task(other)]
    assert [t.id for t in board.store.tasks(include_archived=True, order="title")] == [other, task]
    assert w.delete_archived(task, T0) is True
    assert board.store.task(task) is None
    assert (board.store.runs(task), board.store.comments(task), board.store.events(task)) == ([], [], [])
    assert board.store.links() == []


def test_a_reclaim_by_hand_records_what_stopping_the_worker_came_to(board: Board) -> None:
    w = board.writer
    assert w.reclaim(w.create("idle", T0), "r", T0) is False
    task, claim = board.claimed()
    w.fail(task, "crashed", "x", T0, limit=5)
    claim = w.claim(task, LOCK, T0)
    assert claim is not None
    assert w.reclaim(task, "hung", T0, termination={"signal": "TERM"}) is True
    row = board.store.task(task)
    assert row is not None and (row.status, row.consecutive_failures) == ("ready", 0)
    run = board.store.runs(task)[-1]
    assert (run.error, run.metadata) == ("manual_reclaim: hung", {"signal": "TERM"})
    assert board.last(task, "reclaimed") == {"manual": True, "reason": "hung", "prev_lock": LOCK,
                                             "retry_status": "ready", "signal": "TERM"}
    with pytest.raises(ClaimLost):
        w.heartbeat(claim, T0)


# --- the dispatcher and the holder -----------------------------------------------------------------


def test_a_claim_opens_one_run_and_only_its_holder_writes_under_it(board: Board) -> None:
    w = board.writer
    with pytest.raises(UnknownTask):
        w.claim(TaskId("t_nope"), LOCK, T0)
    task = w.create("t", T0, assignee="w1", max_runtime=Seconds(30))
    assert w.claim(task, LOCK, T0, expect_assignee="w2") is None  # reassigned since the gate
    claim = w.claim(task, LOCK, T0, ttl=Seconds(100), expect_assignee="w1")
    assert claim == Claim(task, claim.run, LOCK, EpochSeconds(int(T0) + 100))  # type: ignore[union-attr]
    assert w.claim(task, ClaimLock("other:2"), T0) is None
    row = board.store.task(task)
    assert row is not None and claim_of(row) == claim and row.started_at == int(T0)
    [run] = board.store.runs(task)
    assert (run.profile, run.claim_lock, run.max_runtime_seconds, run.ended_at) == ("w1", LOCK, 30, None)
    later = w.heartbeat(claim, EpochSeconds(int(T0) + 50), ttl=Seconds(100))  # type: ignore[arg-type]
    assert later.expires == int(T0) + 150
    assert board.store.task(task).last_heartbeat_at == int(T0) + 50  # type: ignore[union-attr]
    renewed = w.renew(later, EpochSeconds(int(T0) + 60), ttl=Seconds(200))
    assert renewed is not None and renewed.expires == int(T0) + 260
    assert board.store.runs(task)[0].claim_expires == int(T0) + 260
    assert w.renew(later, EpochSeconds(int(T0) + 10_000)) is None  # expired: never extended
    w.adopt(renewed, 77, "fp", T0)
    with pytest.raises(ClaimLost):  # a second worker for one claim is refused (main records only the first)
        w.adopt(renewed, 78, "fp2", T0)
    assert board.store.task(task).worker_pid == 77  # type: ignore[union-attr]
    assert board.store.runs(task)[0].worker_pid == 77
    w.complete(renewed, "result", None, T0, metadata={"k": 1})
    row = board.store.task(task)
    assert row is not None and (row.status, row.result, claim_of(row)) == ("done", "result", None)
    run = board.store.runs(task)[0]
    assert (run.outcome, run.summary, run.metadata) == ("completed", "result", {"k": 1})
    with pytest.raises(ClaimLost):
        w.complete(renewed, "again", None, T0)
    with pytest.raises(ClaimLost):
        w.adopt(renewed, 1, "fp", T0)


def test_a_claim_on_a_task_whose_parent_is_open_sends_it_back(board: Board) -> None:
    w = board.writer
    parent = w.create("p", T0)
    child = w.create("c", T0)
    board.main_writes("INSERT INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent, child))
    assert w.claim(child, LOCK, T0) is None
    assert board.status(child) == "todo"
    assert board.last(child, "claim_rejected") == {"reason": "parents_not_done"}
    assert w.claim(w.create("t", T0, start=Start.TRIAGE), LOCK, T0) is None
    locked = w.create("l", T0)
    board.main_writes("UPDATE tasks SET claim_lock = 'main:1' WHERE id = ?", (locked,))
    assert w.claim(locked, LOCK, T0) is None


def test_a_holder_cannot_complete_while_a_parent_is_open(board: Board) -> None:
    w = board.writer
    parent = w.create("p", T0)
    w.complete_by_hand(parent, T0, result="r")
    task = w.create("t", T0, parents=[parent])
    claim = w.claim(task, LOCK, T0)
    assert claim is not None
    w.move_by_hand(parent, S.TODO, T0)
    with pytest.raises(MoveRefused):
        w.complete(claim, "r", "s", T0)
    assert board.status(task) == "running"


def test_a_holder_blocks_its_task(board: Board) -> None:
    w = board.writer
    task, claim = board.claimed()
    w.block(claim, "need input", T0, kind="needs_input")
    row = board.store.task(task)
    assert row is not None and (row.status, row.block_kind, row.block_recurrences) == ("blocked", "needs_input", 1)
    # main's payload (hermes_cli/kanban_db.py: reason, kind, recurrences, source_status)
    assert board.last(task, "blocked") == {"reason": "need input", "kind": "needs_input", "recurrences": 1,
                                           "source_status": "ready"}
    assert board.store.runs(task)[0].outcome == "blocked"
    with pytest.raises(ClaimLost):
        w.block(claim, "again", T0)


def test_the_sweep_ends_expired_claims_and_the_breaker_trips(board: Board) -> None:
    w = board.writer
    task, _claim = board.claimed()
    fresh, held = board.claimed("fresh")
    w.renew(held, T0, ttl=Seconds(10_000))
    late = EpochSeconds(int(T0) + (15 * 60))
    assert w.expire(late) == [task]
    assert board.status(task) == "ready"
    assert board.status(fresh) == "running"
    reclaimed = board.last(task, "reclaimed")
    assert reclaimed == {"error": f"claim expired (lock={LOCK})", "failures": 1, "retry_status": "ready",
                         "stale_lock": LOCK, "worker_pid": None, "claim_expires": int(late), "now": int(late)}
    again = w.claim(task, LOCK, late)
    assert again is not None
    assert w.expire(EpochSeconds(int(late) + 15 * 60)) == [task]
    row = board.store.task(task)
    assert row is not None and (row.status, row.consecutive_failures) == ("blocked", 2)
    assert board.last(task, "gave_up") == {"failures": 2, "limit": 2, "error": f"claim expired (lock={LOCK})"}


def test_a_failure_of_a_run_no_longer_current_is_refused(board: Board) -> None:
    w = board.writer
    task, claim = board.claimed()
    with pytest.raises(ClaimLost):
        w.fail(task, "crashed", "x", T0, run=claim.run + 1)  # type: ignore[arg-type]
    assert w.fail(task, "timed_out", "y" * 600, T0, run=claim.run) == "ready"
    row = board.store.task(task)
    assert row is not None and row.last_failure_error == "y" * 500
    with pytest.raises(MoveRefused):
        w.fail(task, "crashed", "x", T0)  # it is not running


def test_settling_wakes_parks_lands_waiting_tasks_and_recovers_breaker_blocks(board: Board) -> None:
    w = board.writer
    parked = w.create("parked", T0)
    w.move_by_hand(parked, S.SCHEDULED, T0)
    board.main_writes("UPDATE tasks SET scheduled_until = ? WHERE id = ?", (int(T0) + 5, parked))
    stale_run, _claim = board.claimed("stale")
    board.main_writes("UPDATE tasks SET status = 'scheduled', scheduled_until = ? WHERE id = ?",
                      (int(T0) + 5, stale_run))  # a park with its run left open (an older writer)
    assert w.settle(T0) == 0  # not yet
    assert w.settle(EpochSeconds(int(T0) + 5)) == 2
    assert board.status(parked) == "ready"
    assert board.last(parked, "unblocked") == {"reason": "scheduled deadline elapsed", "status": "ready",
                                               "deadline": int(T0) + 5}
    [run] = board.store.runs(stale_run)
    assert (run.status, run.summary, run.ended_at) == ("reclaimed", "invariant recovery on scheduled wake",
                                                       int(T0) + 5)


def test_settling_promotes_a_parentless_todo_and_demotes_a_gated_ready(board: Board) -> None:
    w = board.writer
    loose = w.create("loose", T0)
    board.main_writes("UPDATE tasks SET status = 'todo' WHERE id = ?", (loose,))
    parent = w.create("p", T0)
    gated = w.create("g", T0)
    board.main_writes("INSERT INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent, gated))
    assert w.settle(T0) == 2
    assert board.status(loose) == "ready"
    assert board.kinds(loose)[-1] == "promoted" and board.last(loose, "promoted") is None
    assert board.status(gated) == "todo"
    assert board.last(gated, "dependency_wait") == {"reason": "parent_not_done", "demoted": True, "parent": parent}


def test_reopening_a_parent_sends_its_ready_children_back(board: Board) -> None:
    w = board.writer
    parent = w.create("p", T0)
    w.complete_by_hand(parent, T0, result="r")
    child = w.create("c", T0, parents=[parent])
    assert board.status(child) == "ready"
    w.move_by_hand(parent, S.TRIAGE, T0)
    assert board.status(child) == "todo"
    assert board.last(child, "dependency_wait")["parent"] == parent  # type: ignore[index]


def test_a_breaker_block_returns_when_its_limit_allows_and_a_persons_block_stays(board: Board) -> None:
    w = board.writer
    first, _ = board.claimed("first")
    second, _ = board.claimed("second")
    child = w.create("child", T0, parents=[first, second])
    for task in (first, second):
        assert w.fail(task, "crashed", "boom", T0, limit=1) == "blocked"
    capped, _ = board.claimed("capped", max_retries=1)
    w.fail(capped, "crashed", "boom", T0)
    sticky, _ = board.claimed("sticky")
    w.fail(sticky, "crashed", "boom", T0, limit=1)
    board.main_writes("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?, 'gave_up', ?, ?)",
                      (sticky, json.dumps({"sticky": True}), int(T0)))
    person = w.create("person", T0)
    w.block_by_hand(person, "mine", "transient", T0)
    gated = w.create("gated", T0, parents=[child])
    board.main_writes("UPDATE tasks SET status = 'blocked' WHERE id = ?", (gated,))
    assert w.settle(T0) == 2  # under the default limit (2) one failure no longer holds a card
    for task, expected in ((first, "ready"), (second, "ready"), (capped, "blocked"), (sticky, "blocked"),
                           (person, "blocked"), (gated, "blocked"), (child, "todo")):
        assert board.status(task) == expected, task
    assert board.kinds(first)[-1] == "promoted"


def test_claim_of_needs_a_run_a_lock_and_an_expiry(board: Board) -> None:
    w = board.writer
    task = w.create("t", T0)
    row = board.store.task(task)
    assert row is not None and claim_of(row) is None
