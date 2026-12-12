"""Folder picker for a gateway. Only the gateway user's home and active project roots
are browsable. A listing never grants file access or permission to create a different path.
"""

import hashlib
import heapq
import os
import stat
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.rpc import methods as m
from hermes.rpc.artifact_files import DirectoryIdentity, checked_path, folder_entries, sensitive
from hermes.rpc.handlers.completion import terminal
from hermes.rpc.server import Call, Fail
from hermes.store.projects import open_projects
from hermes.tools.files.routing import host_files

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

_PAGE = 256
_CAN_CREATE = os.mkdir in os.supports_dir_fd and os.open in os.supports_dir_fd and hasattr(os, "O_NOFOLLOW")


def _root(services: Services, path: Path, cwd: str | None) -> Path:
    home = Path.home().resolve()
    if path.is_relative_to(home):
        return home
    with closing(open_projects(services.home.path)) as store:
        choices = [Path(folder.path) for project in store.projects() for folder in project.folders]
    if cwd:
        choices.append(Path(cwd))
    for root in choices:
        if root.is_absolute() and root.name and path.is_relative_to(root):
            return root
    raise PermissionError


def _directory(services: Services, params: m.BrowseFolders | m.CreateFolder) -> tuple[DirectoryIdentity, Path, str]:
    row = services.catalog.get(params.session) if params.session else None
    if params.session is not None and row is None:
        raise Fail("not_found", "This conversation is unavailable.")
    ctx, _ = terminal(services, row)
    if not host_files(ctx):
        raise Fail("unsupported", "The session's terminal has a separate filesystem.")
    raw = params.path if params.path is not None else str(Path.home().resolve())
    cwd = row.cwd if row else None
    root = _root(services, Path(raw), cwd)
    path = checked_path(services.home, str(root), raw)
    if path.is_relative_to(services.home.root):
        raise PermissionError
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise PermissionError
    identity = "\0".join((services.epoch, params.session or "", cwd or "", str(path),
                          str(info.st_dev), str(info.st_ino)))
    source = hashlib.sha256(identity.encode()).hexdigest()
    if params.source is not None and params.source != source:
        raise Fail("conflict", "The folder changed. Refresh the listing.")
    return DirectoryIdentity(path, info), root, source


def verify_selection(services: Services, selection: m.BrowseFolders) -> None:
    """Recheck the listing inside the conversation's exclusive move."""
    try:
        _directory(services, selection)
    except (OSError, RuntimeError, ValueError):
        raise Fail("conflict", "The folder changed. Refresh the listing.") from None


def browse(call: Call[Services], params: m.BrowseFolders) -> m.FolderPage:
    if params.after is not None and not params.source:
        raise Fail("invalid_params", "Refresh the folder before requesting another page.")
    try:
        directory, root, source = _directory(call.services, params)
        path = directory.path
        children = (entry[:-1] for entry in folder_entries(call.services.home, path, root=directory)
                    if entry.endswith("/") and entry[:-1] > (params.after or "")
                    and ":" not in entry and "\\" not in entry)
        page = heapq.nsmallest(_PAGE + 1, children)
        return m.FolderPage(path=str(path), parent=None if path == root else str(path.parent),
                            folders=tuple(page[:_PAGE]), source=source, more=len(page) > _PAGE, can_create=_CAN_CREATE)
    except (OSError, RuntimeError, ValueError):
        raise Fail("not_found", "This folder is unavailable.") from None


def create(call: Call[Services], params: m.CreateFolder) -> m.FolderPage:
    name = params.name
    if (not name.strip() or not name.isprintable() or any(char in name for char in "/\\:")
            or name.startswith(".") or sensitive(Path(params.path) / name)):
        raise Fail("invalid_params", "Enter one visible folder name.", path="$.name")
    try:
        directory, _, _ = _directory(call.services, params)
        if not _CAN_CREATE:
            raise Fail("unsupported", "This host cannot create folders relative to an open directory.")
        with directory.opened() as fd:
            os.mkdir(name, 0o700, dir_fd=fd)
            directory.verify()
    except FileExistsError:
        raise Fail("conflict", "That name is already taken.") from None
    except (OSError, RuntimeError, ValueError):
        raise Fail("not_found", "Could not create a folder here.") from None
    return browse(call, m.BrowseFolders(path=str(directory.path / name), session=params.session))
