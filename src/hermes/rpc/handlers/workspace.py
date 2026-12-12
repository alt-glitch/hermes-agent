"""Read-only project files on the machine that owns the selected conversation.

The caller presents the cwd it saw on the session. The stored session decides
where a lookup starts. Carry the listing's source through every descent and
preview so a reconnect or a different workspace cannot retarget an old click.
"""

import hashlib
import heapq
import stat
from typing import TYPE_CHECKING

from hermes.rpc import methods as m
from hermes.rpc.artifact_files import DirectoryIdentity, checked_path, folder_entries, read
from hermes.rpc.artifacts import ArtifactFile
from hermes.rpc.handlers import folders
from hermes.rpc.handlers.completion import terminal
from hermes.rpc.server import Call, Fail, Handlers
from hermes.tools.files.routing import host_files

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

_PAGE = 256
_SKIP = frozenset({"node_modules", "bower_components", "build", "dist", "target", "venv", "__pycache__", "Pods"})


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.FOLDERS_LIST)(folders.browse)
    handlers.add(m.FOLDERS_CREATE)(folders.create)
    handlers.add(m.FILES_LIST)(list_files)
    handlers.add(m.FILES_PREVIEW)(preview_file)


def _workspace(call: Call[Services], params: m.ListWorkspace | m.PreviewWorkspace) -> tuple[DirectoryIdentity, str]:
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
    identity = "\0".join((services.epoch, params.session, row.cwd, "host", str(info.st_dev), str(info.st_ino)))
    source = hashlib.sha256(identity.encode()).hexdigest()
    if params.source != source and (params.source is not None or params.path):
        raise Fail("conflict", "The workspace changed. Refresh the project files.")
    return DirectoryIdentity(root, info), source


def list_files(call: Call[Services], params: m.ListWorkspace) -> m.WorkspaceDirectory:
    if params.after is not None and not params.source:
        raise Fail("invalid_params", "Refresh the directory before requesting another page.")
    try:
        root, source = _workspace(call, params)
        home = call.services.home
        directory = checked_path(home, params.cwd, str(root.path / params.path)) if params.path else root.path
        entries = (
            m.WorkspaceEntry(name=name, directory=item.endswith("/"))
            for item in folder_entries(home, directory, root=root)
            if (name := item.removesuffix("/")) > (params.after or "")
            and name not in _SKIP and ":" not in name and "\\" not in name
        )
        page = heapq.nsmallest(_PAGE + 1, entries, key=lambda item: item.name)
        return m.WorkspaceDirectory(entries=tuple(page[:_PAGE]), more=len(page) > _PAGE, source=source)
    except (OSError, RuntimeError, ValueError):
        raise Fail("not_found", "This workspace folder is unavailable.") from None


def preview_file(call: Call[Services], params: m.PreviewWorkspace) -> ArtifactFile:
    try:
        root, _ = _workspace(call, params)
        return read(call.services.home, params.cwd, str(root.path / params.path), root=root)
    except (OSError, RuntimeError, ValueError):
        raise Fail("not_found", "This workspace file is unavailable.") from None
