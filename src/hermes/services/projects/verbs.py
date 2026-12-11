"""Each `hermes project` request run against the profile's `projects.db`, with `main`'s screens: results on
stdout, refusals as `project: <message>` on stderr; exit 1 for a project or folder that is not there, 2 for
input refused.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import assert_never

from hermes.services.projects.request import (
    AddFolder,
    Archive,
    BindBoard,
    Create,
    ListProjects,
    ProjectRef,
    RemoveFolder,
    Rename,
    Request,
    SetPrimary,
    Show,
    Use,
)
from hermes.store.projects import DuplicatePrimary, NewProject, Project, ProjectStore

Say = Callable[[str], None]


class Missing(Exception):
    """A project or folder the request names is not there (exit 1)."""


PointBoard = Callable[[str, str], object]  # (board, folder): the bound board's default folder (kanban's writer)


def run(store: ProjectStore, request: Request, say: Say, point_board: PointBoard | None = None) -> int:
    """*point_board* is called after a bind with the board and the project's primary folder, when it has
    one (`main` points the bound board's `default_workdir` there, best effort)."""
    try:
        return _run(store, request, say, point_board)
    except Missing as missing:
        print(f"project: {missing}", file=sys.stderr)
        return 1
    except DuplicatePrimary as duplicate:
        found = duplicate.existing
        print(
            f"project: folder already belongs to project '{found.slug}' ({found.id}); switch to it instead of "
            "creating a duplicate",
            file=sys.stderr,
        )
        return 2


def _run(store: ProjectStore, request: Request, say: Say, point_board: PointBoard | None) -> int:
    match request:
        case Create():
            return _create(store, request, say)
        case ListProjects(include_archived=everything):
            return _list(store, everything, say)
        case Show(project=ref):
            show(_project(store, ref), say)
        case AddFolder(project=ref, path=path, label=label, primary=primary):
            project = _project(store, ref)
            store.add_folder(project.id, path, label=label, primary=primary)
            say(f"Added {path} to {project.slug}")
        case RemoveFolder(project=ref, path=path, typed=typed):
            project = _project(store, ref)
            if not store.remove_folder(project.id, path):
                raise Missing(f"folder not in project: {typed}")
            say(f"Removed {typed} from {project.slug}")
        case Rename(project=ref, name=name, typed=typed):
            project = _project(store, ref)
            store.rename(project.id, name)
            say(f"Renamed {project.slug} -> {typed}")
        case SetPrimary(project=ref, path=path, typed=typed):
            project = _project(store, ref)
            if not store.set_primary(project.id, path):
                raise Missing(
                    f"'{typed}' is not a folder of {project.slug}; add it first with `hermes project add-folder`."
                )
            say(f"Set primary of {project.slug} -> {typed}")
        case Use(project=ref):
            if ref is None:
                store.set_active(None)
                say("Cleared active project")
            else:
                project = _project(store, ref)
                store.set_active(project.id)
                say(f"Active project: {project.slug}")
        case Archive(project=ref, archived=archived):
            project = _project(store, ref)
            store.set_archived(project.id, archived)
            say(f"{'Archived' if archived else 'Restored'} {project.slug}")
        case BindBoard(project=ref, board=board, typed=typed):
            project = _project(store, ref)
            store.set_board(project.id, board)
            if board and project.primary_path and point_board is not None:
                point_board(typed, project.primary_path)
            say(f"Bound {project.slug} -> board {typed}" if board else f"Unbound board from {project.slug}")
        case _:
            assert_never(request)
    return 0


def _project(store: ProjectStore, ref: ProjectRef) -> Project:
    project = store.project(ref)
    if project is None:
        raise Missing(f"no such project: {ref}")
    return project


def _create(store: ProjectStore, request: Create, say: Say) -> int:
    pid = store.create(
        NewProject(
            request.name,
            request.slug,
            request.folders,
            request.primary,
            request.description,
            request.icon,
            request.color,
            request.board,
        )
    )
    if request.use:
        store.set_active(pid)
    project = store.project(pid)
    if project is None:  # another writer deleted it between the two transactions
        print("project: vanished after create", file=sys.stderr)
        return 2
    say(f"Created project {project.slug} ({pid})")
    show(project, say)
    return 0


def _list(store: ProjectStore, everything: bool, say: Say) -> int:
    active = store.active_id()
    projects = store.projects(include_archived=everything)
    if not projects:
        say("No projects yet. Create one with `hermes project create <name>`.")
    for p in projects:
        flags = " (archived)" if p.archived else ""
        say(f"{'*' if p.id == active else ' '} {p.slug:<24} {p.name}{flags}  [{len(p.folders)} folder(s)]")
    return 0


def show(project: Project, say: Say) -> None:
    say(f"{project.slug}  [{project.id}]{' (archived)' if project.archived else ''}")
    say(f"  name:    {project.name}")
    for label, value in (
        ("about", project.description),
        ("board", project.board_slug),
        ("primary", project.primary_path),
    ):
        if value:
            say(f"  {label}:{' ' * (8 - len(label))}{value}")
    if project.folders:
        say("  folders:")
        for folder in project.folders:
            say(f"   {' *' if folder.is_primary else '  '} {folder.path}{f' ({folder.label})' if folder.label else ''}")
