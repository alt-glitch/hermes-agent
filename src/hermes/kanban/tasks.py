"""Validate a person's task draft before entering the board transaction."""

from collections.abc import Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Literal

from hermes.core.home import ProfileId
from hermes.kanban.boards import Board
from hermes.store.kanban_workflow import SCRATCH, Directory, ModelPin, TaskFields, Workspace, Worktree
from hermes.store.kanban_writes import KanbanRefused
from hermes.store.projects import Project, open_projects

EFFORTS = ("inherit", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")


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
) -> tuple[Workspace, Project | None]:
    """An omitted workspace follows the board project. Explicit scratch opts out (#106342).

    Read projects in the creator's profile. The worker may live in a different one.
    """
    link = requested
    if link is None and choice != SCRATCH:
        inherited = board.meta.get("project_id")
        if isinstance(inherited, str):
            link = inherited
    project = None
    if link and link.strip():
        with closing(open_projects(home)) as store:
            project = store.project(link.strip())
    workspace = choice or SCRATCH
    if project and project.primary_path:
        if workspace == SCRATCH:
            workspace = Worktree()
    elif isinstance(workspace, Worktree) and workspace.path is None:
        workspace = replace(workspace, path=default_directory(board))
    return workspace, project
