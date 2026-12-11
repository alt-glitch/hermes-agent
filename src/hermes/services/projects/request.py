"""`hermes project` arguments parsed once: each verb is one frozen request, and the three kinds of text a
user types for a project (an id-or-slug reference, a slug, a folder path) become their own types here.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, NewType

from hermes.core import paths
from hermes.store.projects import FolderPath, ProjectSlug

ProjectRef = NewType("ProjectRef", str)  # what the user typed for a project: an id, else a slug

_SLUG = re.compile(r"[a-z0-9][a-z0-9\-_]{0,63}")


class Invalid(ValueError):
    """Input `main` refuses with exit 2 (`project: <message>`)."""


def parse_slug(raw: str) -> ProjectSlug | None:
    """A project or board slug: stripped, lowercased, checked; None for blank."""
    text = raw.strip().lower()
    if not text:
        return None
    if not _SLUG.fullmatch(text):
        raise Invalid(
            f"invalid project slug {raw!r}: must be 1-64 chars, lowercase alphanumerics / hyphens / "
            "underscores, not starting with '-' or '_'"
        )
    return ProjectSlug(text)


def slug_from_name(name: str) -> ProjectSlug:
    """The slug a name suggests (runs of anything else become one `-`)."""
    text = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-_")
    return ProjectSlug(text[:64].strip("-_") or "project")


def parse_name(raw: str) -> str:
    name = raw.strip()
    if not name:
        raise Invalid("project name must not be empty")
    return name


def folder_path(raw: str, environ: Mapping[str, str]) -> FolderPath:
    """Absolute (against the working directory), `~` expanded, without a trailing separator."""
    spelled = os.path.abspath(paths.expand_user(raw.strip(), environ))
    return FolderPath(spelled.rstrip("/\\") or spelled)


@dataclass(frozen=True, slots=True)
class Create:
    name: str
    slug: ProjectSlug
    folders: tuple[FolderPath, ...]
    primary: FolderPath | None
    description: str  # "" when not given (stored as NULL)
    icon: str
    color: str
    board: ProjectSlug | None
    use: bool


@dataclass(frozen=True, slots=True)
class ListProjects:
    include_archived: bool


@dataclass(frozen=True, slots=True)
class Show:
    project: ProjectRef


@dataclass(frozen=True, slots=True)
class AddFolder:
    project: ProjectRef
    path: FolderPath
    label: str | None
    primary: bool


@dataclass(frozen=True, slots=True)
class RemoveFolder:
    project: ProjectRef
    path: FolderPath
    typed: str  # the screen repeats the path as typed


@dataclass(frozen=True, slots=True)
class Rename:
    project: ProjectRef
    name: str
    typed: str


@dataclass(frozen=True, slots=True)
class SetPrimary:
    project: ProjectRef
    path: FolderPath
    typed: str


@dataclass(frozen=True, slots=True)
class Use:
    project: ProjectRef | None  # None clears the active project


@dataclass(frozen=True, slots=True)
class Archive:
    project: ProjectRef
    archived: bool


@dataclass(frozen=True, slots=True)
class BindBoard:
    project: ProjectRef
    board: ProjectSlug | None  # None unbinds
    typed: str


Request = Create | ListProjects | Show | AddFolder | RemoveFolder | Rename | SetPrimary | Use | Archive | BindBoard


def parse(action: str, args: Any, environ: Mapping[str, str]) -> Request:
    """argparse's namespace for *action* (a verb or alias) as a request; `Invalid` for refused input."""
    ref = ProjectRef(str(getattr(args, "project", None) or ""))
    match action:
        case "create":
            return _create(args, environ)
        case "list" | "ls":
            return ListProjects(bool(args.include_archived))
        case "show":
            return Show(ref)
        case "add-folder":
            return AddFolder(ref, folder_path(args.path, environ), args.label, bool(args.primary))
        case "remove-folder":
            return RemoveFolder(ref, folder_path(args.path, environ), args.path)
        case "rename":
            return Rename(ref, parse_name(args.name), args.name)
        case "set-primary":
            return SetPrimary(ref, folder_path(args.path, environ), args.path)
        case "use":
            return Use(ref or None)
        case "archive" | "restore":
            return Archive(ref, action == "archive")
        case "bind-board":
            return BindBoard(ref, parse_slug(args.board), args.board)
    raise Invalid(f"Unknown project action: {action}")


def _create(args: Any, environ: Mapping[str, str]) -> Create:
    name = parse_name(args.name)
    slug = (parse_slug(args.slug) if args.slug else None) or slug_from_name(name)
    folders = list(dict.fromkeys(p for p in (folder_path(raw, environ) for raw in args.folders) if p))
    primary = folder_path(args.primary, environ) if args.primary else None
    if primary is not None and primary not in folders:
        folders.insert(0, primary)
    if primary is None and folders:
        primary = folders[0]
    board = parse_slug(args.board) if args.board else None
    return Create(name, slug, tuple(folders), primary, args.description or "", args.icon or "", args.color or "", board,
                  bool(args.use))
