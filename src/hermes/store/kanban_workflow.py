"""The kanban state machine as data: who may move a task from which status, and where it lands.

Every status write in `kanban_writes` goes through `rule(move)`; a move whose source is not in its
rule's `sources` is refused, so the table below is the whole of the board's lifecycle (`main` spread
it over 98 conditional writes in 8 files; `formal/kanban_dispatch/README.md`). `MANUAL` is `main`'s
matrix of the moves a person may ask for by hand (`hermes_cli/kanban_workflow.py`), which the
dashboard, the desktop and `kanban.move` offer.
"""

import enum
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal, NewType, assert_never

from hermes.core.ids import TaskId
from hermes.store.kanban import Task, TaskStatus

RunId = NewType("RunId", int)  # `task_runs.id`
ClaimLock = NewType("ClaimLock", str)  # `<host>:<pid>` of the claimer

S = TaskStatus
#: Parents in these statuses release their children (`main`'s `_parents_satisfied`).
PARENT_DONE = frozenset({S.DONE, S.ARCHIVED})


class Actor(enum.Enum):
    OPERATOR = "operator"  # a person: CLI, desktop, dashboard, chat
    DISPATCHER = "dispatcher"  # the tick: claims, sweeps, renewals, failures it observes
    HOLDER = "holder"  # the worker holding the task's claim; its writes carry the claim
    KERNEL = "kernel"  # landing after another write changed a parent


class Landing(enum.Enum):
    """Where a move puts the task."""

    FIXED = "fixed"  # the rule's `target`
    PARENTS = "parents"  # `ready` when every parent is done, else `todo`
    RETRY = "retry"  # back to the phase the run was claimed from (`review` or `ready`), parents permitting
    RESUME = "resume"  # where the task left off by its newest lifecycle event (`review` or `ready`), parents permitting


class Move(enum.Enum):
    CREATE = "create"
    PROMOTE = "promote"  # parents all done: todo -> ready
    DEMOTE = "demote"  # a parent reopened or was linked: ready -> todo
    CLAIM = "claim"
    CLAIM_REVIEW = "claim_review"
    COMPLETE = "complete"  # the holder's verdict
    APPROVE = "approve"  # a person completes by hand (also out of review)
    BLOCK = "block"
    BLOCK_BY_HAND = "block_by_hand"  # a person: to `blocked`, `todo` (dependency) or `triage` (a loop)
    REQUEST_REVIEW = "request_review"
    REQUEST_CHANGES = "request_changes"
    REOPEN_REVIEW = "reopen_review"
    MANUAL_PROMOTE = "manual_promote"
    FAIL = "fail"  # crash, timeout, spawn failure: the run ends without a verdict
    TRIP = "trip"  # the failure breaker: too many failures in a row
    EXPIRE = "expire"  # the sweep ends a claim past its expiry
    RECLAIM = "reclaim"  # a person ends the run regardless of expiry
    UNBLOCK = "unblock"
    RECOVER = "recover"  # a breaker block whose limit was raised (or counter reset) returns on its own
    SCHEDULE = "schedule"
    WAKE = "wake"
    ARCHIVE = "archive"
    MANUAL = "manual"  # a person's move by hand, checked against `MANUAL`


@dataclass(frozen=True, slots=True)
class Rule:
    actor: Actor
    sources: frozenset[TaskStatus]
    landing: Landing
    target: TaskStatus | None = None  # with `Landing.FIXED`


_WAITING = frozenset({S.TODO, S.READY})
_LIVE = frozenset({S.TRIAGE, S.TODO, S.SCHEDULED, S.READY, S.RUNNING, S.BLOCKED, S.REVIEW})


def rule(move: Move) -> Rule:
    match move:
        case Move.CREATE:
            return Rule(Actor.OPERATOR, frozenset(), Landing.PARENTS)
        case Move.PROMOTE:
            return Rule(Actor.KERNEL, frozenset({S.TODO}), Landing.RESUME)
        case Move.DEMOTE:
            return Rule(Actor.KERNEL, frozenset({S.READY, S.REVIEW}), Landing.FIXED, S.TODO)
        case Move.CLAIM:
            return Rule(Actor.DISPATCHER, frozenset({S.READY}), Landing.FIXED, S.RUNNING)
        case Move.CLAIM_REVIEW:
            return Rule(Actor.DISPATCHER, frozenset({S.REVIEW}), Landing.FIXED, S.RUNNING)
        case Move.COMPLETE:
            return Rule(Actor.HOLDER, frozenset({S.RUNNING}), Landing.FIXED, S.DONE)
        case Move.APPROVE:
            return Rule(Actor.OPERATOR, frozenset({S.RUNNING, S.READY, S.BLOCKED, S.REVIEW}), Landing.FIXED, S.DONE)
        case Move.BLOCK:
            return Rule(Actor.HOLDER, frozenset({S.RUNNING, S.READY, S.TODO}), Landing.FIXED, S.BLOCKED)
        case Move.BLOCK_BY_HAND:
            return Rule(Actor.OPERATOR, frozenset({S.RUNNING, S.READY}), Landing.FIXED, S.BLOCKED)
        case Move.REQUEST_REVIEW:
            return Rule(Actor.HOLDER, frozenset({S.RUNNING, S.READY}), Landing.FIXED, S.REVIEW)
        case Move.REQUEST_CHANGES:
            return Rule(Actor.HOLDER, frozenset({S.RUNNING}), Landing.PARENTS)
        case Move.REOPEN_REVIEW:
            return Rule(Actor.OPERATOR, frozenset({S.REVIEW}), Landing.PARENTS)
        case Move.MANUAL_PROMOTE:
            return Rule(Actor.OPERATOR, frozenset({S.TODO, S.BLOCKED}), Landing.FIXED, S.READY)
        case Move.FAIL | Move.EXPIRE | Move.RECLAIM:
            actor = Actor.OPERATOR if move is Move.RECLAIM else Actor.DISPATCHER
            return Rule(actor, frozenset({S.RUNNING}), Landing.RETRY)
        case Move.TRIP:
            return Rule(Actor.DISPATCHER, frozenset({S.RUNNING}), Landing.FIXED, S.BLOCKED)
        case Move.UNBLOCK:
            return Rule(Actor.OPERATOR, frozenset({S.BLOCKED, S.SCHEDULED}), Landing.RESUME)
        case Move.RECOVER:
            return Rule(Actor.KERNEL, frozenset({S.BLOCKED}), Landing.RESUME)
        case Move.SCHEDULE:
            return Rule(Actor.OPERATOR, frozenset({S.TODO, S.READY, S.RUNNING, S.BLOCKED}), Landing.FIXED, S.SCHEDULED)
        case Move.WAKE:
            return Rule(Actor.KERNEL, frozenset({S.SCHEDULED}), Landing.PARENTS)
        case Move.ARCHIVE:
            return Rule(Actor.OPERATOR, _LIVE | {S.DONE}, Landing.FIXED, S.ARCHIVED)
        case Move.MANUAL:
            return Rule(Actor.OPERATOR, frozenset(MANUAL), Landing.FIXED)
        case _:
            assert_never(move)


#: `main`'s manual matrix (a person's drag or `PATCH status`): source -> allowed targets. Archiving is
#: always allowed (`Move.ARCHIVE`); `archived` is a source (restore).
MANUAL = MappingProxyType(
    {
        S.TRIAGE: frozenset({S.TODO, S.READY}),
        S.TODO: frozenset({S.TRIAGE, S.SCHEDULED, S.READY}),
        S.SCHEDULED: frozenset({S.TRIAGE, S.TODO, S.READY}),
        S.READY: frozenset({S.TRIAGE, S.TODO, S.SCHEDULED, S.BLOCKED, S.REVIEW, S.DONE}),
        S.RUNNING: frozenset({S.TRIAGE, S.TODO, S.SCHEDULED, S.READY, S.BLOCKED, S.REVIEW, S.DONE}),
        S.BLOCKED: frozenset({S.TRIAGE, S.TODO, S.SCHEDULED, S.READY, S.DONE}),
        S.REVIEW: frozenset({S.TRIAGE, S.TODO, S.READY, S.DONE}),
        S.DONE: frozenset({S.TRIAGE, S.TODO, S.READY}),
        S.ARCHIVED: frozenset({S.TRIAGE, S.TODO, S.READY}),
    }
)


def can_move(source: TaskStatus, target: TaskStatus) -> bool:
    """A person may ask for `source -> target` (verbs still apply their own gates)."""
    if source == target:
        return False
    return target is S.ARCHIVED or target in MANUAL.get(source, frozenset())


def landing(parents_done: bool) -> TaskStatus:
    return S.READY if parents_done else S.TODO


def waiting(status: str) -> bool:
    """A task whose place is decided by its parents (`formal/kanban_dispatch` `PromotionExact`)."""
    return status in _WAITING


# --- what a new task is made with -------------------------------------------------------------------


class Start(enum.Enum):
    """Where a new task starts."""

    LAND = "land"  # `ready`, or `todo` while a parent is not done
    TRIAGE = "triage"  # `--triage`: a specifier fleshes it out first
    BLOCKED = "blocked"  # `--initial-status blocked`: parked for a person


@dataclass(frozen=True, slots=True)
class Scratch:
    """A fresh scratch directory per run (`main`'s default)."""

    kind: Literal["scratch"] = "scratch"


@dataclass(frozen=True, slots=True)
class Directory:
    """An existing directory the worker runs in."""

    path: Path
    kind: Literal["dir"] = "dir"


@dataclass(frozen=True, slots=True)
class Worktree:
    """A git worktree; path and branch are derived by the dispatcher when not given."""

    path: Path | None = None
    branch: str | None = None
    kind: Literal["worktree"] = "worktree"


type Workspace = Scratch | Directory | Worktree
SCRATCH = Scratch()


@dataclass(frozen=True, slots=True)
class ModelPin:
    """The model a worker runs with instead of its profile's (a provider only ever comes with a model)."""

    model: str
    provider: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskFields:
    """The fields a person can edit without changing a card's place or dependencies."""

    title: str
    body: str
    priority: int
    assignee: str | None
    model: ModelPin | None
    effort: str

    @classmethod
    def of(cls, task: Task) -> TaskFields:
        return cls(
            title=task.title,
            body=task.body or "",
            priority=task.priority,
            assignee=task.assignee,
            model=ModelPin(task.model_override, task.provider_override) if task.model_override else None,
            effort=task.reasoning_effort or "inherit",
        )


@dataclass(frozen=True, slots=True)
class TaskProject:
    """The three project facts a board needs across profiles."""

    id: str
    slug: str
    primary_path: str | None


@dataclass(frozen=True, slots=True)
class Goal:
    """Goal mode: the worker keeps going until its goal is judged met, within `max_turns`."""

    max_turns: int | None = None


def workspace_columns(
    workspace: Workspace,
    project: TaskProject | None,
    task: TaskId,
    title: str,
) -> tuple[str, str | None, str | None]:
    """Record a distinct checkout per task without creating a directory before dispatch."""
    match workspace:
        case Scratch():
            return "scratch", None, None
        case Directory(path=path):
            return "dir", str(path), None
        case Worktree(path=path, branch=branch):
            if project:
                if path is None and project.primary_path:
                    path = Path(project.primary_path) / ".worktrees" / task
                if not branch:
                    suffix = re.sub(r"[^a-z0-9._-]+", "-", title.strip().lower()).strip("-")[:40].strip("-")
                    branch = f"{project.slug}/{task}" + (f"-{suffix}" if suffix else "")
            return "worktree", str(path) if path is not None else None, branch
        case _:
            assert_never(workspace)
