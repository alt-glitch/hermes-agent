"""Two dispatchers and three workers on one real `kanban.db`, each on its own connection, with a clock the
test moves and workers that crash: the board's invariants hold after every step.

Bug classes KB-1 (a task `ready` with an undone parent), KB-4 / C17 (more than one owner of a running task),
and the operator's kanban invariants (`formal/kanban_dispatch/README.md`): one open run per task, an expired
claim never honoured, no dependency cycle, a parent finishing promotes exactly its ready children.

The test keeps its own record of every claim it was given (when it expires, whether it ended) and checks each
holder's write against it: a write the record says is stale must be refused, a live one accepted. Claims come
from two places: the store's claim directly (a CLI `kanban claim`, a second host) and the real `Dispatcher.tick`
(renew, sweep, promote, claim and spawn through a fake process table whose spawns sometimes fail). Broken
variants (a claim without the status check, no expiry check, no cycle check, promotion left to a later sweep)
fail it: `_refs/tmp/services-kanban/broken/`.
"""

import contextlib
import os
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from hermes.core.ids import TaskId
from hermes.core.units import EpochSeconds, epoch_seconds, seconds
from hermes.services.kanban.dispatcher import Cap, Caps, Dispatcher, Worker
from hermes.store.kanban import Task, TaskStatus, open_board
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_transaction import Claim, ClaimLost, KanbanRefused
from hermes.store.kanban_workflow import ClaimLock
from hermes.store.kanban_writes import BoardWriter, Verdict

TTL = 3
AGENTS = ("a1", "a2", "a3")
DISPATCHERS = 2


@dataclass
class Held:
    """The test's own record of one claim."""

    claim: Claim
    agent: str
    expires: float
    ended: bool = False

    def live(self, now: int) -> bool:
        return not self.ended and now < self.expires


class Fleet:
    """The process table and spawner the real dispatcher drives: a worker is alive while its agent is."""

    def __init__(self, board: Board) -> None:
        self.board = board
        self.agent_of: dict[int, str] = {}
        self.failing = False
        self.paused = False

    def held(self) -> bool:
        return self.paused

    def alive(self, worker: Worker) -> bool:
        return self.board.alive.get(self.agent_of.get(worker.pid, ""), False)

    def stop(self, worker: Worker) -> None:
        return None

    def spawn(self, task: Task, claim: Claim) -> Worker:
        if self.failing:
            raise OSError("profile not found")
        agent = task.assignee or ""
        board = self.board
        for held in board.held:  # a run the tick itself just ended (a dead worker booked) is over
            ended = board.raw.execute("SELECT ended_at FROM task_runs WHERE id = ?", (held.claim.run,)).fetchone()
            if held.claim.task == claim.task and ended is not None and ended[0] is not None:
                held.ended = True
        assert not any(h.claim.task == claim.task and h.live(board.now) for h in board.held), "claimed twice"
        board.held.append(Held(claim, agent, claim.expires))
        pid = 1000 + len(self.agent_of)
        self.agent_of[pid] = agent
        return Worker(pid)


class Board(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.tmp: Path | None = None

    @initialize(directory=st.integers(0, 10**9))
    def open(self, directory: int) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix=f"kanban-{directory}-"))
        path = self.tmp / "kanban.db"
        self.stores = [open_board(path) for _ in range(DISPATCHERS + len(AGENTS) + 1)]
        self.people = BoardWriter(self.stores[0].db)
        self.dispatchers = [ClaimWriter(s.db) for s in self.stores[1 : 1 + DISPATCHERS]]
        self.workers = {a: ClaimWriter(s.db) for a, s in zip(AGENTS, self.stores[1 + DISPATCHERS :], strict=True)}
        self.raw = sqlite3.connect(path)
        self.now = 1_000
        self.tasks: list[TaskId] = []
        self.held: list[Held] = []
        self.alive = dict.fromkeys(AGENTS, True)
        self.fleet = Fleet(self)
        self.ticks = [
            Dispatcher(store, self.fleet, self.fleet, ClaimLock(f"host:d{n}"), seconds(TTL), pause=self.fleet)
            for n, store in enumerate(self.stores[1 : 1 + DISPATCHERS])
        ]

    def at(self) -> EpochSeconds:
        return epoch_seconds(self.now)

    def teardown(self) -> None:
        if self.tmp is None:
            return
        self.raw.close()
        for store in self.stores:
            store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- people -------------------------------------------------------------------------------------

    @rule(parents=st.lists(st.integers(0, 20), max_size=2), assignee=st.sampled_from(AGENTS))
    def create(self, parents: list[int], assignee: str) -> None:
        chosen = tuple(dict.fromkeys(self.tasks[i % len(self.tasks)] for i in parents)) if self.tasks else ()
        self.tasks.append(self.people.create("t", self.at(), assignee=assignee, parents=chosen))

    @precondition(lambda self: len(self.tasks) >= 2)
    @rule(p=st.integers(0, 20), c=st.integers(0, 20))
    def link(self, p: int, c: int) -> None:
        parent, child = self.tasks[p % len(self.tasks)], self.tasks[c % len(self.tasks)]
        with contextlib.suppress(KanbanRefused):
            self.people.link(parent, child, self.at())

    @precondition(lambda self: self.tasks)
    @rule(p=st.integers(0, 20), c=st.integers(0, 20))
    def unlink(self, p: int, c: int) -> None:
        self.people.unlink(self.tasks[p % len(self.tasks)], self.tasks[c % len(self.tasks)], self.at())

    @precondition(lambda self: self.tasks)
    @rule(
        i=st.integers(0, 20),
        verb=st.sampled_from(["unblock", "reclaim", "approve", "block", "archive", "todo", "ready"]),
    )
    def by_hand(self, i: int, verb: str) -> None:
        task = self.tasks[i % len(self.tasks)]
        try:
            match verb:
                case "unblock":
                    if not self.people.unblock(task, self.at()):
                        return
                case "reclaim":
                    self.people.reclaim(task, None, self.at())
                case "approve":
                    if self.people.complete_by_hand(task, self.at(), result="ok", force=True) is not Verdict.DONE:
                        return
                case "block":
                    if not self.people.block_by_hand(task, "by hand", None, self.at()):
                        return
                case "archive":
                    self.people.archive(task, self.at())
                case _:
                    self.people.move_by_hand(task, TaskStatus(verb), self.at())
        except KanbanRefused:
            return
        self._ended(task)

    # --- the dispatchers ----------------------------------------------------------------------------

    @precondition(lambda self: self.tasks)
    @rule(d=st.integers(0, DISPATCHERS - 1), i=st.integers(0, 20), agent=st.sampled_from(AGENTS))
    def claim(self, d: int, i: int, agent: str) -> None:
        task = self.tasks[i % len(self.tasks)]
        claim = self.dispatchers[d].claim(task, ClaimLock(f"host:{agent}"), self.at(), seconds(TTL))
        if claim is not None:
            assert not any(h.claim.task == task and h.live(self.now) for h in self.held), "claimed twice"
            self.held.append(Held(claim, agent, claim.expires))

    @rule(d=st.integers(0, DISPATCHERS - 1))
    def sweep(self, d: int) -> None:
        """Renew the claims of workers seen alive, then expire what is past its time."""
        for held in self.held:
            if self.alive[held.agent] and held.live(self.now):
                renewed = self.dispatchers[d].renew(held.claim, self.at(), seconds(TTL))
                assert renewed is not None, "a live claim was not renewed"
                held.expires = renewed.expires
        for task in self.dispatchers[d].expire(self.at()):
            self._ended(task)

    @rule(d=st.integers(0, DISPATCHERS - 1), failing=st.booleans(), spawns=st.none() | st.integers(0, 2))
    def dispatch(self, d: int, failing: bool, spawns: int | None) -> None:
        """One real dispatcher tick: renew its live workers, book dead ones, sweep, promote, claim and spawn."""
        self.fleet.failing = failing
        result = self.ticks[d].tick(self.at(), Caps(spawns=Cap(spawns)))
        assert not (self.fleet.paused and result.spawned), "spawned while the emergency stop was held"
        for task in result.renewed:
            for held in self.held:
                if held.claim.task == task and held.live(self.now):
                    held.expires = self.now + TTL
        for task in (*result.reclaimed, *result.spawn_failed, *result.crashed):
            self._ended(task)

    @rule(seconds=st.integers(1, TTL + 1))
    def tick(self, seconds: int) -> None:
        self.now += seconds

    @rule(d=st.integers(0, DISPATCHERS - 1))
    def settle(self, d: int) -> None:
        BoardWriter(self.stores[1 + d].db).settle(self.at())

    # --- the workers --------------------------------------------------------------------------------

    @precondition(lambda self: self.held)
    @rule(i=st.integers(0, 50), verb=st.sampled_from(["heartbeat", "complete", "block"]))
    def holder_writes(self, i: int, verb: str) -> None:
        held = self.held[i % len(self.held)]
        live = held.live(self.now)
        writer = self.workers[held.agent]
        try:
            if verb == "heartbeat":
                held.expires = writer.heartbeat(held.claim, self.at(), seconds(TTL)).expires
            elif verb == "complete":
                writer.complete(held.claim, "result", None, self.at())
            else:
                writer.block(held.claim, "needs input", self.at())
        except ClaimLost:
            assert not live, f"a live claim was refused: {held}"
            return
        except KanbanRefused:
            return  # a parent reopened: the holder may not complete yet
        assert live, f"an expired or ended claim was honoured: {held} at {self.now}"
        if verb != "heartbeat":
            self._ended(held.claim.task)

    @rule(on=st.booleans())
    def pause(self, on: bool) -> None:
        """`hermes pause` / `hermes resume`."""
        self.fleet.paused = on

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
    max_examples=int(os.environ.get("KANBAN_EXAMPLES", "150")),
    stateful_step_count=40,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
TestBoard = Board.TestCase
