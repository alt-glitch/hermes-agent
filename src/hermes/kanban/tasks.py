"""Validate a person's task draft before entering the board transaction."""

import re
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from datetime import tzinfo
from pathlib import Path
from typing import Literal

from hermes.core import clock
from hermes.core.home import ProfileId
from hermes.core.ids import task_id
from hermes.core.units import EpochSeconds
from hermes.kanban.boards import Board, required_slug
from hermes.store.kanban import KanbanStore, Task, park_deadline
from hermes.store.kanban_workflow import SCRATCH, Directory, ModelPin, TaskFields, TaskProject, Workspace, Worktree
from hermes.store.kanban_writes import Claim, ClaimLost, KanbanRefused, claim_of
from hermes.store.projects import open_projects

EFFORTS = ("inherit", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")


def owner(store: KanbanStore, env: Mapping[str, str], now: EpochSeconds) -> Claim | None:
    if not (name := env.get("HERMES_KANBAN_TASK")) or env.get("HERMES_CRON_SESSION"):
        return None
    record = store.task(task_id(name))
    current = claim_of(record) if record else None
    if (
        current is None
        or str(current.run) != env.get("HERMES_KANBAN_RUN_ID")
        or current.lock != env.get("HERMES_KANBAN_CLAIM_LOCK")
        or current.expires <= now
    ):
        raise ClaimLost(f"{name}: this worker no longer owns the assigned run")
    return current


def skill_names(names: Sequence[str]) -> list[str] | None:
    """Stripped and deduplicated; a comma-joined name is refused (`main`'s `_normalize_task_skills`)."""
    if not names:
        return None
    cleaned: list[str] = []
    for raw in names:
        name = raw.strip()
        if not name:
            continue
        if "," in name:
            raise KanbanRefused(
                f"skill name cannot contain comma: {name!r} "
                "(pass a list of separate names instead of a comma-joined string)"
            )
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def model_pin(model: str | None, provider: str | None) -> ModelPin | None:
    model, provider = (model or "").strip() or None, (provider or "").strip() or None
    if provider and not model:
        raise KanbanRefused("provider_override requires a model_override")
    return ModelPin(model, provider) if model else None


def validated(fields: TaskFields) -> TaskFields:
    if not fields.title.strip():
        raise KanbanRefused("title is required")
    if not -(2**63) <= fields.priority < 2**63:
        raise KanbanRefused("priority must fit in a 64-bit integer")
    if fields.effort not in EFFORTS:
        raise KanbanRefused(f"invalid reasoning effort: {fields.effort!r}")
    assignee = ProfileId.parse(fields.assignee).name if fields.assignee else None
    pin = model_pin(fields.model.model, fields.model.provider) if fields.model else None
    return replace(fields, title=fields.title.strip(), assignee=assignee, model=pin)


type WorkspaceKind = Literal["scratch", "dir", "worktree"]


def default_directory(board: Board) -> Path | None:
    raw = board.meta.get("default_workdir")
    return Path(raw.strip()).expanduser() if isinstance(raw, str) and raw.strip() else None


def default_kind(directory: Path | None) -> WorkspaceKind:
    if directory is None:
        return "scratch"
    for parent in (directory, *directory.parents):
        marker = parent / ".git"
        if marker.is_file() or (marker / "HEAD").is_file():
            return "worktree"
    return "dir"


def workspace(board: Board, kind: WorkspaceKind, directory: Path | None) -> Workspace:
    if kind == "scratch":
        if directory:
            raise KanbanRefused("a scratch task cannot use a project directory")
        return SCRATCH
    path = directory if kind == "worktree" else directory or default_directory(board)
    if path is None:
        if kind == "worktree":
            return Worktree()
        raise KanbanRefused("a directory workspace requires a path")
    if not path.is_absolute():
        raise KanbanRefused("workspace path must be absolute")
    return Directory(path) if kind == "dir" else Worktree(path)


def resolve_workspace(
    home: Path,
    board: Board,
    choice: Workspace | None,
    requested: str | None = None,
    *,
    source: Task | None = None,
) -> tuple[Workspace, TaskProject | None]:
    """An omitted workspace follows the board project. Explicit scratch opts out (#106342).

    Read projects in the creator's profile. The worker may live in a different one.
    """
    link = requested
    inherited_project = None
    if source and source.project_id and link is None:
        inherited_project = _child_project(source, choice)
        if inherited_project is not None:
            link = source.project_id
    if link is None and choice != SCRATCH:
        inherited = board.meta.get("project_id")
        if isinstance(inherited, str):
            link = inherited
    project = inherited_project
    if link and link.strip():
        with closing(open_projects(home)) as store:
            if found := store.project(link.strip()):
                project = TaskProject(found.id, found.slug, found.primary_path)
    workspace = choice or SCRATCH
    if project and project.primary_path:
        if workspace == SCRATCH:
            workspace = Worktree()
    elif isinstance(workspace, Worktree) and workspace.path is None:
        workspace = replace(workspace, path=default_directory(board))
    return workspace, project


def completion_contract(value: str | None) -> str:
    """`--completion-contract`: `local-only` (the default), `OWNER/REPO`, or an exact GitHub PR URL."""
    if value is None or value == "local-only":
        return "local-only"
    if not (_REPO.fullmatch(value) or _PR.fullmatch(value)):
        raise KanbanRefused("completion_contract must be local-only, OWNER/REPO, or an exact GitHub PR URL")
    return value


_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_PR = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)")


def _child_project(task: Task, choice: Workspace | None) -> TaskProject | None:
    """Recover a shared board's project without opening the creator's profile (#67567)."""
    if not task.project_id or not task.workspace_path:
        return None
    path = Path(task.workspace_path)
    if not path.is_absolute():
        return None
    if task.workspace_kind == "dir" and isinstance(choice, Directory) and choice.path.resolve() == path.resolve():
        return TaskProject(task.project_id, required_slug(task.project_id), str(path))
    if (
        choice is not None
        or task.workspace_kind != "worktree"
        or path.name != task.id
        or path.parent.name != ".worktrees"
    ):
        return None
    prefix, _, leaf = (task.branch_name or "").partition("/")
    slug = prefix if leaf == task.id or leaf.startswith(task.id + "-") else task.project_id
    return TaskProject(task.project_id, required_slug(slug), str(path.parent.parent))


def deadline(reason: str | None, until: str | None, zone: tzinfo) -> int | None:
    """Never silently turn an unreadable wake time into an indefinite park."""
    if until and until.strip():
        return int(clock.parse_instant(until, zone).epoch_seconds)
    stamp = park_deadline(reason, zone)
    if stamp is None and reason and re.search(r"\bSCHEDULED_UNTIL\b", reason, re.I):
        raise KanbanRefused("unreadable SCHEDULED_UNTIL marker: expected SCHEDULED_UNTIL=<ISO8601>")
    return stamp
