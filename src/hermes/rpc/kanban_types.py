"""Desktop task operations and read-only worker evidence."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskFile:
    id: int
    filename: str
    size: int
    content_type: str | None
    created_at: int
    uploaded_by: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskFileRef:
    board: str
    task: str
    id: int


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskUpload:
    board: str
    task: str
    filename: str
    content: str
    content_type: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskDownload:
    file: TaskFile
    content: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskProblem:
    severity: str
    kind: str
    title: str
    detail: str
    suggested: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkerLog:
    exists: bool
    size_bytes: int
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkerChange:
    board: str
    task: str
    run: int | None
    assignee: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class EstimateTask:
    board: str
    title: str
    body: str
    task: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskEstimate:
    est_tokens: int
    complexity: Literal["S", "M", "L"] | None
    rationale: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TaskDependency:
    board: str
    parent: str
    child: str
    linked: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanTask:
    board: str
    task: str
    decompose: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ExportBoard:
    board: str
    destination: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportBoard:
    archive: str


@dataclass(frozen=True, slots=True, kw_only=True)
class ImportedBoard:
    board: str
    requested_board: str
    name: str
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class BoardCursor:
    instance: str
    event: int


@dataclass(frozen=True, slots=True, kw_only=True)
class BoardPoll:
    board: str
    cursor: BoardCursor | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class BoardNotice:
    id: int
    kind: str
    task: str
    title: str


@dataclass(frozen=True, slots=True, kw_only=True)
class BoardDelta:
    cursor: BoardCursor
    changed: bool
    notices: tuple[BoardNotice, ...]
    more: bool
