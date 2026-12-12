"""Project files on the machine that owns the selected conversation.

The caller presents the cwd it saw on the session. The stored session decides
where a lookup starts. Carry the listing's source through every descent and
preview so a reconnect or a different workspace cannot retarget an old click.
"""

import hashlib
import heapq
import stat
from typing import TYPE_CHECKING

from hermes.rpc import methods as m
from hermes.rpc.artifact_files import (
    DirectoryIdentity,
    checked_path,
    download_entry,
    entry_version,
    listed_entries,
    read,
)
from hermes.rpc.artifacts import ArtifactChunk, ArtifactFile
from hermes.rpc.handlers import folders, workspace_rename
from hermes.rpc.handlers.completion import terminal
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.live.sessions import Busy, BusyElsewhere
from hermes.rpc.server import Call, Fail, Handlers
from hermes.tools import ToolContext
from hermes.tools.files.routing import host_files

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

_PAGE = 256


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.FOLDERS_LIST)(folders.browse)
    handlers.add(m.FOLDERS_CREATE)(folders.create)
    handlers.add(m.FILES_LIST)(list_files)
    handlers.add(m.FILES_BROWSE)(browse)
    handlers.add(m.FILES_PREVIEW)(preview_file)
    handlers.add(m.FILES_DOWNLOAD)(download)
    handlers.add(m.FILES_RENAME)(rename)


def _workspace(call: Call[Services], params: m.ListWorkspace | m.PreviewWorkspace | m.RenameWorkspace
               ) -> tuple[DirectoryIdentity, str, ToolContext]:
    services = call.services
    row = services.catalog.get(params.session)
    if row is None:
        raise Fail("not_found", "This conversation is unavailable.")
    if not row.cwd or row.cwd != params.cwd:
        raise Fail("conflict", "The workspace changed. Refresh the project files.")
    if params.path and (not params.path.isprintable() or "\\" in params.path or ":" in params.path
                        or any(part in {"", ".", ".."} for part in params.path.split("/"))):
        raise Fail("invalid_params", "Choose a path within the listed workspace.", path="$.path")
    ctx, _ = terminal(services, row)
    if not host_files(ctx):
        raise Fail("unsupported", "The session's terminal has a separate filesystem.")
    root = checked_path(services.home, row.cwd, row.cwd)
    if root.is_relative_to(services.home.root) or root.as_posix() in {"/boot", "/dev", "/etc", "/proc", "/sys"}:
        raise PermissionError
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise PermissionError
    identity = "\0".join((services.epoch, str(services.home.path), params.session, row.cwd, "host",
                           str(info.st_dev), str(info.st_ino)))
    source = hashlib.sha256(identity.encode()).hexdigest()
    if params.source != source and (params.source is not None or params.path):
        raise Fail("conflict", "The workspace changed. Refresh the project files.")
    return DirectoryIdentity(root, info), source, ctx


def list_files(call: Call[Services], params: m.ListWorkspace) -> m.WorkspaceDirectory:
    page = browse(call, params, versions=False)
    return m.WorkspaceDirectory(entries=page.entries, more=page.more, source=page.source)


def browse(call: Call[Services], params: m.ListWorkspace, *, versions: bool = True) -> m.WorkspaceBrowse:
    if params.after is not None and not params.source:
        raise Fail("invalid_params", "Refresh the directory before requesting another page.")
    try:
        root, source, _ = _workspace(call, params)
        home = call.services.home
        directory = checked_path(home, params.cwd, str(root.path / params.path)) if params.path else root.path
        entries = ((name, info) for name, info in listed_entries(home, directory, root=root)
                   if name > (params.after or "") and not workspace_rename.hidden(name))
        page = heapq.nsmallest(_PAGE + 1, entries, key=lambda item: item[0])
        shown = page[:_PAGE]
        rows = tuple(m.WorkspaceEntry(name=name, directory=stat.S_ISDIR(info.st_mode)) for name, info in shown)
        tokens = {name: entry_version(source, directory / name, info) for name, info in shown} if versions else {}
        return m.WorkspaceBrowse(entries=rows, more=len(page) > _PAGE, source=source,
                                 versions=tokens, can_rename=versions and workspace_rename.available())
    except (OSError, RuntimeError, ValueError):
        raise Fail("not_found", "This workspace folder is unavailable.") from None


def preview_file(call: Call[Services], params: m.PreviewWorkspace) -> ArtifactFile:
    try:
        root, _, _ = _workspace(call, params)
        return read(call.services.home, params.cwd, str(root.path / params.path), root=root)
    except (OSError, RuntimeError, ValueError):
        raise Fail("not_found", "This workspace file is unavailable.") from None


def download(call: Call[Services], params: m.DownloadWorkspace) -> ArtifactChunk:
    try:
        root, source, _ = _workspace(call, params)
        path = checked_path(call.services.home, params.cwd, str(root.path / params.path))
        if (not params.path or any(workspace_rename.hidden(part) for part in params.path.split("/"))
                or path.is_relative_to(call.services.home.root)):
            raise PermissionError
        return download_entry(path, root, source, params.version, params.offset)
    except (OSError, RuntimeError, ValueError):
        raise Fail("not_found", "This workspace file is unavailable.") from None


def rename(call: Call[Services], params: m.RenameWorkspace) -> m.WorkspaceEntry:
    services = call.services
    row = services.catalog.get(params.session)
    if row is None:
        raise Fail("not_found", "This conversation is unavailable.")
    key = session_ref(row.id)

    def apply() -> tuple[m.WorkspaceEntry, None]:
        if (any(not proc.finished for proc in services.engine.processes(key))
                or any(not tree.settled for tree in services.engine.delegations(key))):
            raise Fail("busy", "Wait for background work to finish before renaming.")
        root, _, ctx = _workspace(call, params)
        return workspace_rename.rename(ctx, root, params), None

    try:
        return services.live.exclusive(key, apply)
    except (Busy, BusyElsewhere):
        raise Fail("busy", "Wait for this turn to finish before renaming.") from None
    except FileExistsError:
        raise Fail("conflict", "That name is already taken.") from None
    except (OSError, RuntimeError, ValueError):
        raise Fail("not_found", "This file or folder cannot be renamed.") from None
