"""A profile's `projects.db` on `main`'s schema: projects (named multi-folder workspaces, bound to
kanban boards), their folders, and the upgrade of a file an older `main` wrote (four columns
`main` added to `projects` later, as one step; the file has no version number).

Writes take values already parsed by the caller (`ProjectId`, `ProjectSlug`, `FolderPath`); each is one
transaction, and a project's primary folder is kept in both places `main` keeps it
(`projects.primary_path` and `project_folders.is_primary`) by every write that moves it.
"""

import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import NewType

from hermes.store.db import Database
from hermes.store.migrate import Plan, Step

_LATER = ("board_slug", "primary_path", "icon", "color")  # `projects` columns in the order `main` added them
_OPTIONAL = ("description", "icon", "color", "board_slug", "primary_path")
_ACTIVE = "active_id"

ProjectId = NewType("ProjectId", str)        # `p_` + 8 hex, made here
ProjectSlug = NewType("ProjectSlug", str)    # `[a-z0-9][a-z0-9_-]{0,63}`, also a board's slug
FolderPath = NewType("FolderPath", str)      # absolute, `~` expanded, no trailing separator


@dataclass(frozen=True, slots=True)
class ProjectFolder:
    path: str  # as stored (another writer may have stored any text)
    label: str | None
    is_primary: bool
    added_at: int


@dataclass(frozen=True, slots=True)
class NewProject:
    name: str                       # stripped, not empty
    slug: ProjectSlug               # the wish: made unique (`-2`, `-3`, ...) when written
    folders: tuple[FolderPath, ...]  # distinct; the primary one included
    primary: FolderPath | None
    description: str = ""  # "" is stored as NULL, as `main` stores an absent one
    icon: str = ""
    color: str = ""
    board: ProjectSlug | None = None


class DuplicatePrimary(Exception):
    """An unarchived project already has this primary folder (f378a8fb3b: duplicates seeded the repo twice)."""

    def __init__(self, existing: Project) -> None:
        super().__init__(existing.slug)
        self.existing = existing


class DuplicateName(Exception):
    """Desktop names must be unique within an agent's visible projects."""


class ProjectModified(Exception):
    """The project changed in another window. Preserve the newer edits."""


class ProjectMissing(Exception):
    """The project was removed before an edit could be committed."""


@dataclass(frozen=True, slots=True)
class Project:
    id: ProjectId
    slug: ProjectSlug
    name: str
    created_at: int
    description: str | None
    icon: str | None
    color: str | None
    board_slug: str | None
    primary_path: str | None
    archived: bool
    folders: tuple[ProjectFolder, ...]


def _have(conn: sqlite3.Connection) -> set[str]:
    return {row[1] for row in conn.execute("PRAGMA table_info(projects)")}


def _add_columns(conn: sqlite3.Connection) -> None:
    for name in _LATER:
        if name not in _have(conn):
            conn.execute(f"ALTER TABLE projects ADD COLUMN {name} TEXT")


def _tables_due(conn: sqlite3.Connection) -> bool:
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    return not {"projects", "project_folders", "project_meta", "discovered_repos",
                "idx_project_folders_path"} <= present


def _create_missing(conn: sqlite3.Connection) -> None:
    from hermes.store.db import statements

    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    for statement in statements((Path(__file__).parent / "schema" / "projects.sql").read_text(encoding="utf-8")):
        name = statement.split("(")[0].split()[2]
        if name not in present:
            conn.execute(statement)


PLAN = Plan((Step("projects.tables", _tables_due, _create_missing),
             Step("projects.columns", lambda c: any(n not in _have(c) for n in _LATER), _add_columns)),
            lambda conn: None, 0, None)


def slug_from_name(name: str) -> ProjectSlug:
    """The slug a name suggests (runs of anything else become one `-`)."""
    text = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-_")
    return ProjectSlug(text[:64].strip("-_") or "project")


def open_projects(home_path: Path) -> ProjectStore:
    """`<home>/projects.db`, created on `main`'s schema when missing."""
    return ProjectStore(Database.open(home_path / "projects.db", "projects.sql", lambda conn: None, PLAN, None,
                                      backup_dir=home_path / "backups" / "projects"))


def inspect_projects(home_path: Path) -> tuple[list[Project], ProjectId | None]:
    """Display a dormant profile's projects without creating or upgrading its database."""
    path = (home_path / "projects.db").absolute()
    if not path.exists():
        return [], None

    def read(conn: sqlite3.Connection) -> tuple[list[Project], ProjectId | None]:
        store = ProjectStore(Database(path, conn))
        return store.projects(include_archived="archived" not in _have(conn)), store.active_id()

    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None)) as source:
        source.execute("BEGIN")
        if not _tables_due(source):
            return read(source)
        # Fill in missing tables on a private copy. _project already defaults absent optional columns.
        with closing(sqlite3.connect(":memory:")) as snapshot:
            source.backup(snapshot)
            _create_missing(snapshot)
            return read(snapshot)


class ProjectStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def close(self) -> None:
        self.db.close()

    def projects(self, *, include_archived: bool = False) -> list[Project]:
        """Oldest first, as `main` lists them."""
        where = "" if include_archived else " WHERE archived = 0"
        return self.db.read(lambda c: [_project(c, r) for r in _rows(c, f"SELECT * FROM projects{where} "
                                                                        "ORDER BY created_at ASC")])

    def project(self, id_or_slug: str) -> Project | None:
        """By id, else by slug (slugs are lowercase, so the slug is looked up lowercased, as `main`)."""
        return self.db.read(lambda c: _find(c, id_or_slug))

    def active_id(self) -> ProjectId | None:
        row = self.db.read(lambda c: c.execute("SELECT value FROM project_meta WHERE key = ?", (_ACTIVE,)).fetchone())
        return ProjectId(row[0]) if row and row[0] else None

    # --- writes: one transaction each ----------------------------------------------------------

    def create(self, new: NewProject, *, now: int | None = None, unique_name: bool = False) -> ProjectId:
        """Write *new* with a fresh id and its slug made unique; `DuplicatePrimary` when an unarchived
        project already has its primary folder (checked inside the same transaction)."""
        pid = ProjectId("p_" + secrets.token_hex(4))
        stamp = int(time.time()) if now is None else now

        def insert(c: sqlite3.Connection) -> ProjectId:
            if unique_name:
                _check_name(c, pid, new.name)
            if new.primary is not None and (existing := _with_primary(c, new.primary)) is not None:
                raise DuplicatePrimary(existing)
            c.execute("INSERT INTO projects (id, slug, name, description, icon, color, board_slug, primary_path, "
                      "created_at, archived) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
                      (pid, _unique_slug(c, new.slug), new.name, new.description or None, new.icon or None,
                       new.color or None, new.board, new.primary, stamp))
            c.executemany("INSERT INTO project_folders (project_id, path, label, is_primary, added_at) "
                          "VALUES (?, ?, NULL, ?, ?)",
                          [(pid, path, int(path == new.primary), stamp) for path in new.folders])
            return pid
        return self.db.write(insert)

    def delete(self, pid: ProjectId, *, expected: Project | None = None) -> bool:
        """Drop the project and its folder links. Neither the folders nor their contents are touched."""
        def remove(c: sqlite3.Connection) -> bool:
            current = _find(c, pid)
            if current is None or current.id != pid:
                return False
            if expected is not None and current != expected:
                raise ProjectModified(pid)
            c.execute("DELETE FROM project_meta WHERE key = ? AND value = ?", (_ACTIVE, pid))
            c.execute("DELETE FROM projects WHERE id = ?", (pid,))
            return True
        return self.db.write(remove)

    def rename(self, pid: ProjectId, name: str) -> bool:
        return self._update(pid, "name", name)

    def edit(self, pid: ProjectId, *, name: str | None, icon: str | None, color: str | None,
             expected: Project | None) -> Project:
        """Apply a Desktop edit without changing the CLI slug, folder links or board binding."""
        def edit(c: sqlite3.Connection) -> Project:
            current = _editable(c, pid, expected)
            if name is not None:
                _check_name(c, pid, name)
            c.execute("UPDATE projects SET name = ?, icon = ?, color = ? WHERE id = ?",
                      (current.name if name is None else name, current.icon if icon is None else icon or None,
                       current.color if color is None else color or None, pid))
            return _editable(c, pid)
        return self.db.write(edit)

    def set_board(self, pid: ProjectId, board: ProjectSlug | None) -> bool:
        return self._update(pid, "board_slug", board)

    def set_archived(self, pid: ProjectId, archived: bool) -> bool:
        return self._update(pid, "archived", int(archived))

    def _update(self, pid: ProjectId, column: str, value: object) -> bool:
        return self.db.write(lambda c: c.execute(f"UPDATE projects SET {column} = ? WHERE id = ?",
                                                 (value, pid)).rowcount > 0)

    def add_folder(self, pid: ProjectId, path: FolderPath, *, label: str | None, primary: bool,
                   now: int | None = None, expected: Project | None = None) -> Project:
        """Add *path* (kept if present; *label* replaces its label when given). It becomes the
        primary folder when asked, or when the project has none."""
        stamp = int(time.time()) if now is None else now

        def add(c: sqlite3.Connection) -> Project:
            _editable(c, pid, expected)
            c.execute("INSERT OR IGNORE INTO project_folders (project_id, path, label, is_primary, added_at) "
                      "VALUES (?, ?, ?, 0, ?)", (pid, path, label, stamp))
            if label is not None:
                c.execute("UPDATE project_folders SET label = ? WHERE project_id = ? AND path = ?", (label, pid, path))
            if primary or c.execute("SELECT 1 FROM project_folders WHERE project_id = ? AND is_primary = 1",
                                    (pid,)).fetchone() is None:
                _make_primary(c, pid, path)
            return _editable(c, pid)
        return self.db.write(add)

    def remove_folder(self, pid: ProjectId, path: FolderPath) -> bool:
        """False when *path* is not a folder of the project. Removing the primary one makes the
        oldest remaining folder primary, or leaves the project without one."""
        def remove(c: sqlite3.Connection) -> bool:
            row = c.execute("SELECT is_primary FROM project_folders WHERE project_id = ? AND path = ?",
                            (pid, path)).fetchone()
            if row is None:
                return False
            c.execute("DELETE FROM project_folders WHERE project_id = ? AND path = ?", (pid, path))
            if row[0]:
                after = c.execute("SELECT path FROM project_folders WHERE project_id = ? ORDER BY added_at ASC "
                                  "LIMIT 1", (pid,)).fetchone()
                if after and after[0]:
                    _make_primary(c, pid, FolderPath(after[0]))
                else:
                    c.execute("UPDATE projects SET primary_path = NULL WHERE id = ?", (pid,))
            return True
        return self.db.write(remove)

    def set_primary(self, pid: ProjectId, path: FolderPath) -> bool:
        """False when *path* is not a folder of the project."""
        def change(c: sqlite3.Connection) -> bool:
            if c.execute("SELECT 1 FROM project_folders WHERE project_id = ? AND path = ?",
                         (pid, path)).fetchone() is None:
                return False
            _make_primary(c, pid, path)
            return True
        return self.db.write(change)

    def set_active(self, pid: ProjectId | None) -> None:
        """Point at *pid*, or clear the pointer (None)."""
        def activate(c: sqlite3.Connection) -> None:
            if pid is None:
                c.execute("DELETE FROM project_meta WHERE key = ?", (_ACTIVE,))
            else:
                _editable(c, pid)
                c.execute("INSERT INTO project_meta (key, value) VALUES (?, ?) "
                          "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (_ACTIVE, pid))
        self.db.write(activate)


def _check_name(c: sqlite3.Connection, pid: ProjectId, name: str) -> None:
    other = c.execute("SELECT name FROM projects WHERE archived = 0 AND id != ?", (pid,))
    if any(existing.strip().lower() == name.lower() for (existing,) in other):
        raise DuplicateName(name)


def _editable(c: sqlite3.Connection, pid: ProjectId, expected: Project | None = None) -> Project:
    current = _find(c, pid)
    if current is None or current.id != pid:
        raise ProjectMissing(pid)
    if expected is not None and current != expected:
        raise ProjectModified(pid)
    return current


def _find(c: sqlite3.Connection, id_or_slug: str) -> Project | None:
    for column, value in (("id", id_or_slug), ("slug", id_or_slug.lower())):
        rows = _rows(c, f"SELECT * FROM projects WHERE {column} = ?", (value,))
        if rows:
            return _project(c, rows[0])
    return None


def _unique_slug(c: sqlite3.Connection, wish: ProjectSlug) -> ProjectSlug:
    """*wish*, else `wish-2`, `wish-3`, ... cut to stay within 64 characters."""
    n, slug = 1, wish
    while c.execute("SELECT 1 FROM projects WHERE slug = ?", (slug,)).fetchone() is not None:
        n += 1
        slug = ProjectSlug(wish[:64 - len(f"-{n}")].rstrip("-_") + f"-{n}")
    return slug


def _with_primary(c: sqlite3.Connection, path: FolderPath) -> Project | None:
    """The oldest unarchived project whose primary folder is *path* (compared as the OS would: case
    folded where the OS folds it). A project with no `primary_path` counts its primary-marked, else
    first, folder."""
    key = os.path.normcase(path)
    for row in _rows(c, "SELECT * FROM projects WHERE archived = 0 ORDER BY created_at ASC"):
        project = _project(c, row)
        primary = project.primary_path or next((f.path for f in project.folders if f.is_primary),
                                               project.folders[0].path if project.folders else None)
        if primary and os.path.normcase(os.path.abspath(primary).rstrip("/\\") or primary) == key:
            return project
    return None


def _make_primary(c: sqlite3.Connection, pid: ProjectId, path: FolderPath) -> None:
    c.execute("UPDATE project_folders SET is_primary = 0 WHERE project_id = ?", (pid,))
    c.execute("UPDATE project_folders SET is_primary = 1 WHERE project_id = ? AND path = ?", (pid, path))
    c.execute("UPDATE projects SET primary_path = ? WHERE id = ?", (path, pid))


def _rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor.execute(sql, args).fetchall()


def _project(conn: sqlite3.Connection, row: sqlite3.Row) -> Project:
    keys = row.keys()
    folders = tuple(ProjectFolder(r[0], r[1], bool(r[2]), r[3]) for r in conn.execute(
        "SELECT path, label, is_primary, added_at FROM project_folders WHERE project_id = ? "
        "ORDER BY is_primary DESC, added_at ASC", (row["id"],)))
    optional = {name: row[name] if name in keys else None for name in _OPTIONAL}
    return Project(id=row["id"], slug=row["slug"], name=row["name"], created_at=row["created_at"],
                   archived=bool(row["archived"]) if "archived" in keys else False, folders=folders, **optional)
