"""Which board a command means, and what the board list shows.

`<root>/kanban.db` is the `default` board; every other board is `<root>/kanban/boards/<slug>/` with
a `board.json` (its identity marker: a directory without one is a stub, never a board). The current
board is `--board`, else `HERMES_KANBAN_BOARD`, else `<root>/kanban/current`, each only while that
board exists and is not archived, else `default`. `HERMES_KANBAN_DB` pins the file itself (what the
dispatcher gives a worker) unless `--board` names one. `<root>` is `HERMES_KANBAN_HOME` or the data root
above any profile: the board is shared by every profile on purpose.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT = "default"
_SLUG = re.compile(r"[a-z0-9][a-z0-9\-_]{0,63}")


class BoardError(ValueError):
    """A slug that cannot name a board; the message is `main`'s."""


def slug_of(raw: str | None) -> str | None:
    text = (raw or "").strip().lower()
    if not text:
        return None
    if not _SLUG.fullmatch(text):
        raise BoardError(
            f"invalid board slug {raw!r}: must be 1-64 chars, lowercase alphanumerics / hyphens / "
            "underscores, not starting with '-' or '_'"
        )
    return text


@dataclass(frozen=True)
class Board:
    slug: str
    name: str
    archived: bool = False
    meta: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Boards:
    root: Path
    environ: Mapping[str, str]

    @classmethod
    def at(cls, data_root: Path, environ: Mapping[str, str]) -> Boards:
        override = environ.get("HERMES_KANBAN_HOME", "").strip()
        return cls(Path(override).expanduser() if override else data_root, environ)

    def directory(self, slug: str) -> Path:
        return self.root / "kanban" / "boards" / slug

    def exists(self, slug: str) -> bool:
        return slug == DEFAULT or (self.directory(slug) / "board.json").exists()

    def board(self, slug: str) -> Board:
        meta: dict[str, Any] = {
            "name": " ".join(p.capitalize() for p in slug.replace("_", "-").split("-") if p) or slug
        }
        try:
            raw = json.loads((self.directory(slug) / "board.json").read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                meta.update(raw)
        except OSError, ValueError:
            pass
        return Board(slug, str(meta.get("name") or ""), bool(meta.get("archived")), meta)

    def current(self, chosen: str | None = None) -> str:
        """The board a command without `--board` means (`chosen`: the `--board` value, already valid)."""
        for candidate in (chosen or "", self.environ.get("HERMES_KANBAN_BOARD", "")):
            try:
                slug = slug_of(candidate)
            except BoardError:
                continue
            if slug and self.exists(slug) and not self.board(slug).archived:
                return slug
        try:
            slug = slug_of((self.root / "kanban" / "current").read_text(encoding="utf-8-sig"))
        except OSError, BoardError:
            slug = None
        return slug if slug and self.exists(slug) else DEFAULT

    def database(self, slug: str, *, explicit: bool) -> Path:
        pin = self.environ.get("HERMES_KANBAN_DB", "").strip()
        if pin and not explicit:
            return Path(pin).expanduser()
        return self.root / "kanban.db" if slug == DEFAULT else self.directory(slug) / "kanban.db"

    def _leaf(self, slug: str, pin: str, default: tuple[str, ...], leaf: str, *, explicit: bool) -> Path:
        """`main`'s `_board_path`: an env pin (a dispatched worker's) wins unless `--board` was given, the
        `default` board keeps the legacy `<root>/kanban/<...>`, others `<board dir>/<leaf>`."""
        pinned = self.environ.get(pin, "").strip() if pin else ""
        if pinned and not explicit:
            return Path(pinned).expanduser()
        return self.root.joinpath("kanban", *default) if slug == DEFAULT else self.directory(slug) / leaf

    def logs(self, slug: str, *, explicit: bool = False) -> Path:
        """Worker logs: `<id>.log` per task."""
        return self._leaf(slug, "", ("logs",), "logs", explicit=explicit)

    def workspaces(self, slug: str, *, explicit: bool = False) -> Path:
        """Scratch workspaces: one directory per task."""
        return self._leaf(slug, "HERMES_KANBAN_WORKSPACES_ROOT", ("workspaces",), "workspaces", explicit=explicit)

    def listed(self, *, include_archived: bool) -> list[Board]:
        """`default` first, then each board directory with a `board.json`, by name case-blind."""
        found, seen = [self.board(DEFAULT)], {DEFAULT}
        parent = self.root / "kanban" / "boards"
        for child in sorted(parent.iterdir(), key=lambda p: p.name.lower()) if parent.is_dir() else ():
            try:
                slug = slug_of(child.name)
            except BoardError:
                continue
            if not slug or slug in seen or not child.is_dir() or not (child / "board.json").exists():
                continue
            board = self.board(slug)
            if board.archived and not include_archived:
                continue
            found.append(board)
            seen.add(slug)
        return found

    def write_meta(self, slug: str, changes: Mapping[str, str | None]) -> dict[str, object]:
        """Update `board.json` as `main`'s `write_board_metadata` does: the file holds the merged entry
        (defaults, what was there, the changes), `created_at` set on the first write, `db_path` never
        stored (it is added to the returned entry). A `name` change that is blank restores the slug's
        display name; an empty `default_workdir` or `project_id` clears it."""
        display = " ".join(p.capitalize() for p in slug.replace("_", "-").split("-") if p) or slug
        meta: dict[str, object] = {
            "slug": slug,
            "name": display,
            "description": "",
            "icon": "",
            "color": "",
            "default_workdir": None,
            "project_id": None,
            "created_at": None,
            "archived": False,
        }
        path = self.directory(slug) / "board.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                meta.update({str(k): v for k, v in raw.items()}, slug=slug)
        except OSError, ValueError:
            pass
        meta.pop("db_path", None)
        for key, value in changes.items():
            if key == "name":
                meta[key] = (value or "").strip() or display
            elif key in ("default_workdir", "project_id"):
                meta[key] = value or None
            else:
                meta[key] = value or ""
        if not meta.get("created_at"):
            meta["created_at"] = int(time.time())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return {**meta, "db_path": str(self.database(slug, explicit=True))}

    def switch(self, slug: str) -> Path:
        """Make `slug` the current board (`<root>/kanban/current`); the caller checked it exists."""
        path = self.root / "kanban" / "current"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(slug + "\n", encoding="utf-8")
        return path
