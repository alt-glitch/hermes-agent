"""A profile's desktop workspaces. Opening a subfolder keeps its enclosing named project."""

from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.home import Home
from hermes.rpc import methods as m
from hermes.rpc.handlers.profiles import roster_history, roster_home
from hermes.rpc.handlers.records import session_of
from hermes.rpc.server import Call, Fail, Handlers, ParamPath
from hermes.store.projects import (
    DuplicateName,
    DuplicatePrimary,
    FolderPath,
    NewProject,
    Project,
    ProjectId,
    ProjectMissing,
    ProjectModified,
    ProjectStore,
    inspect_projects,
    open_projects,
    slug_from_name,
)
from hermes.store.queries import MAX_LIMIT, BadCursor, project_members, project_page

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PROJECTS_LIST)(projects)
    handlers.add(m.PROJECTS_COUNTS)(counts)
    handlers.add(m.PROJECTS_SESSIONS)(sessions)
    handlers.add(m.PROJECTS_OPEN)(open_folder)
    handlers.add(m.PROJECTS_CREATE)(create)
    handlers.add(m.PROJECTS_UPDATE)(update)
    handlers.add(m.PROJECTS_ADD_FOLDER)(add_folder)
    handlers.add(m.PROJECTS_SET_ACTIVE)(set_active)
    handlers.add(m.PROJECTS_DELETE)(delete)


CWD = ParamPath("$.cwd")
PROJECT = ParamPath("$.project")


def directory(raw: str, *, path: ParamPath = CWD) -> Path:
    folder = Path(raw)
    if not folder.is_absolute() or not folder.is_dir():
        raise Fail("invalid_params", "Choose an existing absolute directory.", path=path)
    return folder


def require_project(home: Path, project: str, *, path: ParamPath = PROJECT) -> None:
    with closing(open_projects(home)) as projects:
        target = projects.project(project)
    if target is None or target.archived or target.id != project:
        raise Fail("not_found", "The project no longer exists in this profile.", path=path)


def _snapshot(call: Call[Services], home: Home) -> tuple[list[Project], ProjectId | None]:
    if home.profile != call.services.home.profile:
        return inspect_projects(home.path)
    with closing(open_projects(home.path)) as store:
        return store.projects(), store.active_id()


def projects(call: Call[Services], params: m.RosterRead) -> m.Projects:
    visible, active = _snapshot(call, roster_home(call, params.profile))
    return m.Projects(projects=tuple(visible), active_id=active)


def counts(call: Call[Services], params: m.ProjectScope) -> m.ProjectCounts:
    home = roster_home(call, params.profile)
    visible, _ = _snapshot(call, home)
    with roster_history(call, home) as db:
        if db is None:
            return m.ProjectCounts(counts=tuple(m.ProjectCount(id=p.id, count=0) for p in visible))
        groups = db.read(lambda c: project_members(c, visible, include_archived=params.include_archived))
    return m.ProjectCounts(counts=tuple(m.ProjectCount(id=pid, count=len(ids)) for pid, ids in groups.items()))


def sessions(call: Call[Services], params: m.ProjectSessions) -> m.SessionPage:
    home = roster_home(call, params.profile)
    visible, _ = _snapshot(call, home)
    if not any(project.id == params.id for project in visible):
        raise Fail("not_found", "The project no longer exists in this profile.", path="$.id")
    if not 1 <= params.limit <= MAX_LIMIT:
        raise Fail("invalid_params", f"Choose a page size between 1 and {MAX_LIMIT}.", path="$.limit")
    try:
        with roster_history(call, home) as db:
            if db is None:
                return m.SessionPage(sessions=(), next=None)
            rows, after = db.read(lambda c: project_page(
                c, visible, params.id, include_archived=params.include_archived,
                limit=params.limit, before=params.before))
    except BadCursor:
        raise Fail("invalid_params", "The cursor was not issued for this project.", path="$.before") from None
    return m.SessionPage(sessions=tuple(session_of(row) for row in rows), next=after)


@contextmanager
def _writer(call: Call[Services]) -> Generator[ProjectStore]:
    with closing(open_projects(call.services.home.path)) as store:
        try:
            yield store
        except DuplicateName as error:
            raise Fail("conflict", f"A project named “{error}” already exists for this agent.", path="$.name") from None
        except ProjectMissing:
            raise Fail("not_found", "The project no longer exists in this profile.", path="$.id") from None
        except ProjectModified:
            raise Fail("conflict", "The project changed in another window.", path="$.id") from None


def _name(raw: str) -> str:
    if not (name := raw.strip()):
        raise Fail("invalid_params", "Enter a project name.", path="$.name")
    return name


def create(call: Call[Services], params: m.CreateProject) -> Project:
    """Creating a named project leaves the active folder and active project alone."""
    name = _name(params.name)
    chosen = None if params.folder is None else directory(params.folder, path=ParamPath("$.folder"))
    folder = None if chosen is None else FolderPath(str(chosen.resolve()))
    new = NewProject(name, slug_from_name(name), () if folder is None else (folder,), folder)
    with _writer(call) as store:
        try:
            pid = store.create(new, unique_name=True)
        except DuplicatePrimary as error:
            raise Fail("conflict", f"This folder belongs to “{error.existing.name}”.", path="$.folder") from None
        project = store.project(pid)
        if project is None:
            raise Fail("conflict", "The project was removed while creating it.")
        return project


def update(call: Call[Services], params: m.UpdateProject) -> Project:
    name = None if params.name is None else _name(params.name)
    with _writer(call) as store:
        return store.edit(ProjectId(params.id), name=name, icon=params.icon, color=params.color,
                          expected=params.expected)


def add_folder(call: Call[Services], params: m.AddProjectFolder) -> Project:
    folder = FolderPath(str(directory(params.path, path=ParamPath("$.path")).resolve()))
    with _writer(call) as store:
        return store.add_folder(ProjectId(params.id), folder, label=params.label, primary=params.is_primary,
                                expected=params.expected)


def set_active(call: Call[Services], params: m.ActiveProject) -> m.ActiveProject:
    with _writer(call) as store:
        store.set_active(None if params.id is None else ProjectId(params.id))
    return params


def delete(call: Call[Services], params: m.DeleteProject) -> m.Deleted:
    if call.services.catalog.project_in_use(params.id):
        raise Fail("conflict", "Move the project's chats before removing it.", path="$.id")
    with _writer(call) as store:
        return m.Deleted(deleted=store.delete(ProjectId(params.id), expected=params.expected))


def open_folder(call: Call[Services], params: m.OpenProject) -> Project:
    folder = directory(params.cwd).resolve()
    with _writer(call) as store:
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
