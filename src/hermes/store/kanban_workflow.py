"""The kanban state machine as data: who may move a task from which status, and where it lands.

Every status write in `kanban_writes` goes through `rule(move)`; a move whose source is not in its
rule's `sources` is refused, so the table below is the whole of the board's lifecycle (`main` spread
it over 98 conditional writes in 8 files; `formal/kanban_dispatch/README.md`). `MANUAL` is `main`'s
matrix of the moves a person may ask for by hand (`hermes_cli/kanban_workflow.py`), which the
dashboard, the desktop and `kanban.move` offer.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from types import MappingProxyType
from typing import NewType, assert_never

from hermes.store.kanban import TaskStatus

TaskId = NewType("TaskId", str)  # `t_` + 8 hex digits
RunId = NewType("RunId", int)
ClaimLock = NewType("ClaimLock", str)  # `<host>:<pid>` of the claimer
Epoch = NewType("Epoch", int)  # whole seconds since 1970, as every kanban column stores time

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


class Move(enum.Enum):
    CREATE = "create"
    PROMOTE = "promote"  # parents all done: todo -> ready
    DEMOTE = "demote"  # a parent reopened or was linked: ready -> todo
    CLAIM = "claim"
    CLAIM_REVIEW = "claim_review"
    COMPLETE = "complete"  # the holder's verdict
    APPROVE = "approve"  # a person completes by hand (also out of review)
    BLOCK = "block"
    REQUEST_REVIEW = "request_review"
    FAIL = "fail"  # crash, timeout, spawn failure: the run ends without a verdict
    TRIP = "trip"  # the failure breaker: too many failures in a row
    EXPIRE = "expire"  # the sweep ends a claim past its expiry
    RECLAIM = "reclaim"  # a person ends the run regardless of expiry
    UNBLOCK = "unblock"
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
            return Rule(Actor.KERNEL, frozenset({S.TODO}), Landing.FIXED, S.READY)
        case Move.DEMOTE:
            return Rule(Actor.KERNEL, frozenset({S.READY}), Landing.FIXED, S.TODO)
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
        case Move.REQUEST_REVIEW:
            return Rule(Actor.HOLDER, frozenset({S.RUNNING}), Landing.FIXED, S.REVIEW)
        case Move.FAIL | Move.EXPIRE | Move.RECLAIM:
            actor = Actor.OPERATOR if move is Move.RECLAIM else Actor.DISPATCHER
            return Rule(actor, frozenset({S.RUNNING}), Landing.RETRY)
        case Move.TRIP:
            return Rule(Actor.DISPATCHER, frozenset({S.RUNNING}), Landing.FIXED, S.BLOCKED)
        case Move.UNBLOCK:
            return Rule(Actor.OPERATOR, frozenset({S.BLOCKED}), Landing.PARENTS)
        case Move.SCHEDULE:
            return Rule(Actor.OPERATOR, frozenset({S.TRIAGE, S.TODO, S.READY}), Landing.FIXED, S.SCHEDULED)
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
