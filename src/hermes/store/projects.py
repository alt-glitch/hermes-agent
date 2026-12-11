"""A profile's `projects.db` on `main`'s schema: projects (named multi-folder workspaces, bound to
kanban boards), their folders, and the upgrade of a file an older `main` wrote (four columns
`main` added to `projects` later, as one step; the file has no version number).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from hermes.store.db import Database
from hermes.store.migrate import Plan, Step

_LATER = ("board_slug", "primary_path", "icon", "color")  # `projects` columns in the order `main` added them
_OPTIONAL = ("description", "icon", "color", "board_slug", "primary_path")


@dataclass(frozen=True, slots=True)
class ProjectFolder:
    path: str
    label: str | None
    is_primary: bool
    added_at: int


@dataclass(frozen=True, slots=True)
class Project:
    id: str
    slug: str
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


def open_projects(home_path: Path) -> ProjectStore:
    """`<home>/projects.db`, created on `main`'s schema when missing."""
    return ProjectStore(Database.open(home_path / "projects.db", "projects.sql", lambda conn: None, PLAN, None,
                                      backup_dir=home_path / "backups" / "projects"))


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
        """By id, else by slug."""
        def find(c: sqlite3.Connection) -> Project | None:
            for column in ("id", "slug"):
                rows = _rows(c, f"SELECT * FROM projects WHERE {column} = ?", (id_or_slug,))
                if rows:
                    return _project(c, rows[0])
            return None
        return self.db.read(find)

    def active_id(self) -> str | None:
        row = self.db.read(lambda c: c.execute("SELECT value FROM project_meta WHERE key = 'active_id'").fetchone())
        return row[0] if row and row[0] else None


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
