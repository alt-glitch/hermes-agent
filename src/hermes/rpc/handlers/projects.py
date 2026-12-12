"""A profile's desktop workspaces. Opening a subfolder keeps its enclosing named project."""

from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.rpc import methods as m
from hermes.rpc.server import Call, Fail, Handlers
from hermes.store.projects import DuplicatePrimary, FolderPath, NewProject, Project, open_projects, slug_from_name

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PROJECTS_LIST)(projects)
    handlers.add(m.PROJECTS_OPEN)(open_folder)


def directory(raw: str, *, path: str = "$.cwd") -> Path:
    folder = Path(raw)
    if not folder.is_absolute() or not folder.is_dir():
        raise Fail("invalid_params", "Choose an existing absolute directory.", path=path)
    return folder


def projects(call: Call[Services], params: m.Empty) -> m.Projects:
    with closing(open_projects(call.services.home.path)) as store:
        return m.Projects(projects=tuple(store.projects()))


def open_folder(call: Call[Services], params: m.OpenProject) -> Project:
    folder = directory(params.cwd).resolve()
    with closing(open_projects(call.services.home.path)) as store:
        candidates = ((len(path.parts), project)
                      for project in store.projects() for item in project.folders
                      if (path := Path(item.path)).is_absolute() and folder.is_relative_to(path))
        match = max(candidates, default=None, key=lambda item: item[0])
        if match:
            project = match[1]
        else:
            primary = FolderPath(str(folder))
            name = folder.name or primary
            try:
                pid = store.create(NewProject(name, slug_from_name(name), (primary,), primary))
            except DuplicatePrimary as duplicate:
                # Another window opened the same folder between the read and the insert.
                project = duplicate.existing
            else:
                created = store.project(pid)
                if created is None:
                    raise Fail("conflict", "The project was removed while opening this folder.")
                project = created
        store.set_active(project.id)
        return project
