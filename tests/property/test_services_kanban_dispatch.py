"""Two dispatchers and three workers on one real `kanban.db`, each on its own connection, with a clock the
test moves and workers that crash: the board's invariants hold after every step.

Bug classes KB-1 (a task `ready` with an undone parent), KB-4 / C17 (more than one owner of a running task),
and the operator's kanban invariants (`formal/kanban_dispatch/README.md`): one open run per task, an expired
claim never honoured, no dependency cycle, a parent finishing promotes exactly its ready children.

The test keeps its own record of every claim it was given (when it expires, whether it ended) and checks each
holder's write against it: a write the record says is stale must be refused, a live one accepted. Broken
variants (a claim without the status check, no expiry check, no cycle check, promotion left to a later sweep)
fail it: `_refs/tmp/services/kanban/broken/`.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from hermes.store.kanban import TaskStatus, open_board
from hermes.store.kanban_workflow import ClaimLock, TaskId
from hermes.store.kanban_writes import BoardWriter, Claim, ClaimLost, KanbanRefused, NewTask

TTL = 3
AGENTS = ("a1", "a2", "a3")
DISPATCHERS = 2


@dataclass
class Held:
    """The test's own record of one claim."""

    claim: Claim
    agent: str
    expires: int
    ended: bool = False

    def live(self, now: int) -> bool:
        return not self.ended and now < self.expires


class Board(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.tmp: Path | None = None

    @initialize(directory=st.integers(0, 10**9))
    def open(self, directory: int) -> None:
        import tempfile

        self.tmp = Path(tempfile.mkdtemp(prefix=f"kanban-{directory}-"))
        path = self.tmp / "kanban.db"
        self.stores = [open_board(path) for _ in range(DISPATCHERS + len(AGENTS) + 1)]
        self.people = BoardWriter(self.stores[0].db)
        self.dispatchers = [BoardWriter(s.db) for s in self.stores[1 : 1 + DISPATCHERS]]
        self.workers = {a: BoardWriter(s.db) for a, s in zip(AGENTS, self.stores[1 + DISPATCHERS :], strict=True)}
        self.raw = sqlite3.connect(path)
        self.now = 1_000
        self.tasks: list[TaskId] = []
        self.held: list[Held] = []
        self.alive = dict.fromkeys(AGENTS, True)

    def teardown(self) -> None:
        if self.tmp is None:
            return
        self.raw.close()
        for store in self.stores:
            store.close()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- people -------------------------------------------------------------------------------------

    @rule(parents=st.lists(st.integers(0, 20), max_size=2), assignee=st.sampled_from(AGENTS))
    def create(self, parents: list[int], assignee: str) -> None:
        chosen = tuple(dict.fromkeys(self.tasks[i % len(self.tasks)] for i in parents)) if self.tasks else ()
        self.tasks.append(self.people.create(NewTask(title="t", assignee=assignee, parents=chosen), self.now))

    @precondition(lambda self: len(self.tasks) >= 2)
    @rule(p=st.integers(0, 20), c=st.integers(0, 20))
    def link(self, p: int, c: int) -> None:
        parent, child = self.tasks[p % len(self.tasks)], self.tasks[c % len(self.tasks)]
        try:
            self.people.link(parent, child, self.now)
        except KanbanRefused:
            pass

    @precondition(lambda self: self.tasks)
    @rule(p=st.integers(0, 20), c=st.integers(0, 20))
    def unlink(self, p: int, c: int) -> None:
        self.people.unlink(self.tasks[p % len(self.tasks)], self.tasks[c % len(self.tasks)], self.now)

    @precondition(lambda self: self.tasks)
    @rule(i=st.integers(0, 20), verb=st.sampled_from(["unblock", "reclaim", "approve", "archive", "todo", "ready"]))
    def by_hand(self, i: int, verb: str) -> None:
        task = self.tasks[i % len(self.tasks)]
        try:
            match verb:
                case "unblock":
                    self.people.unblock(task, self.now)
                case "reclaim":
                    self.people.reclaim(task, None, self.now)
                case "approve":
                    self.people.approve(task, "ok", None, self.now)
                case "archive":
                    self.people.archive(task, self.now)
                case _:
                    self.people.move_by_hand(task, TaskStatus(verb), self.now)
        except KanbanRefused:
            return
        self._ended(task)

    # --- the dispatchers ----------------------------------------------------------------------------

    @precondition(lambda self: self.tasks)
    @rule(d=st.integers(0, DISPATCHERS - 1), i=st.integers(0, 20), agent=st.sampled_from(AGENTS))
    def claim(self, d: int, i: int, agent: str) -> None:
        task = self.tasks[i % len(self.tasks)]
        claim = self.dispatchers[d].claim(task, ClaimLock(f"host:{agent}"), self.now, TTL)
        if claim is not None:
            assert not any(h.claim.task == task and h.live(self.now) for h in self.held), "claimed twice"
            self.held.append(Held(claim, agent, claim.expires))

    @rule(d=st.integers(0, DISPATCHERS - 1))
    def sweep(self, d: int) -> None:
        """Renew the claims of workers seen alive, then expire what is past its time."""
        for held in self.held:
            if self.alive[held.agent] and held.live(self.now):
                renewed = self.dispatchers[d].renew(held.claim, self.now, TTL)
                assert renewed is not None, "a live claim was not renewed"
                held.expires = renewed.expires
        for task in self.dispatchers[d].expire(self.now):
            self._ended(task)

    @rule(seconds=st.integers(1, TTL + 1))
    def tick(self, seconds: int) -> None:
        self.now += seconds

    @rule(d=st.integers(0, DISPATCHERS - 1))
    def settle(self, d: int) -> None:
        self.dispatchers[d].settle(self.now)

    # --- the workers --------------------------------------------------------------------------------

    @precondition(lambda self: self.held)
    @rule(i=st.integers(0, 50), verb=st.sampled_from(["heartbeat", "complete", "block"]))
    def holder_writes(self, i: int, verb: str) -> None:
        held = self.held[i % len(self.held)]
        live = held.live(self.now)
        writer = self.workers[held.agent]
        try:
            if verb == "heartbeat":
                held.expires = writer.heartbeat(held.claim, self.now, TTL).expires
            elif verb == "complete":
                writer.complete(held.claim, "result", None, self.now)
            else:
                writer.block(held.claim, "needs input", self.now)
        except ClaimLost:
            assert not live, f"a live claim was refused: {held}"
            return
        except KanbanRefused:
            return  # a parent reopened: the holder may not complete yet
        assert live, f"an expired or ended claim was honoured: {held} at {self.now}"
        if verb != "heartbeat":
            self._ended(held.claim.task)

    @rule(agent=st.sampled_from(AGENTS))
    def crash(self, agent: str) -> None:
        self.alive[agent] = False

    @rule(agent=st.sampled_from(AGENTS))
    def restart(self, agent: str) -> None:
        self.alive[agent] = True

    def _ended(self, task: TaskId) -> None:
        current = self.raw.execute("SELECT current_run_id FROM tasks WHERE id = ?", (task,)).fetchone()
        for held in self.held:
            if held.claim.task == task and (current is None or held.claim.run != current[0]):
                held.ended = True

    # --- invariants ---------------------------------------------------------------------------------

    def _rows(self) -> dict[str, tuple[str, int | None]]:
        return {r[0]: (r[1], r[2]) for r in self.raw.execute("SELECT id, status, current_run_id FROM tasks")}

    def _parents(self) -> dict[str, set[str]]:
        parents: dict[str, set[str]] = {}
        for parent, child in self.raw.execute("SELECT parent_id, child_id FROM task_links"):
            parents.setdefault(child, set()).add(parent)
        return parents

    @invariant()
    def one_open_run_per_task(self) -> None:
        if self.tmp is None:
            return
        open_runs: dict[str, list[int]] = {}
        for run, task in self.raw.execute("SELECT id, task_id FROM task_runs WHERE ended_at IS NULL"):
            open_runs.setdefault(task, []).append(run)
        for task, (status, current) in self._rows().items():
            runs = open_runs.get(task, [])
            assert len(runs) <= 1, f"{task} has open runs {runs}"
            assert (status == "running") == bool(runs), f"{task} is {status} with open runs {runs}"
            assert runs == ([current] if runs else []), f"{task}: current run {current}, open {runs}"

    @invariant()
    def no_cycle(self) -> None:
        if self.tmp is None:
            return
        parents = self._parents()

        def ancestors(task: str) -> set[str]:
            seen: set[str] = set()
            stack = list(parents.get(task, ()))
            while stack:
                node = stack.pop()
                if node not in seen:
                    seen.add(node)
                    stack.extend(parents.get(node, ()))
            return seen

        for task in self._rows():
            assert task not in ancestors(task), f"{task} depends on itself"

    @invariant()
    def promotion_exact(self) -> None:
        """Ready only when parents are done (KB-1); a waiting task with every parent done is ready."""
        if self.tmp is None:
            return
        rows, parents = self._rows(), self._parents()
        for task, (status, _) in rows.items():
            done = all(rows[p][0] in ("done", "archived") for p in parents.get(task, ()))
            if status in ("todo", "ready"):
                assert (status == "ready") == done, f"{task} is {status}, parents done: {done}"

    @invariant()
    def completed_once_per_run(self) -> None:
        if self.tmp is None:
            return
        rows = self.raw.execute(
            "SELECT run_id, COUNT(*) FROM task_events WHERE kind = 'completed' AND run_id IS NOT NULL GROUP BY run_id"
        ).fetchall()
        assert all(count == 1 for _, count in rows), rows


Board.TestCase.settings = settings(
    max_examples=int(__import__("os").environ.get("KANBAN_EXAMPLES", "150")),
    stateful_step_count=40,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
TestBoard = Board.TestCase
