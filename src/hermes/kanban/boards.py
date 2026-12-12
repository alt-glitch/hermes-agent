"""Which board a command means, and what the board list shows.

`<root>/kanban.db` is the `default` board; every other board is `<root>/kanban/boards/<slug>/` with
a `board.json` (its identity marker: a directory without one is a stub, never a board). The current
board is `--board`, else `HERMES_KANBAN_BOARD`, else `<root>/kanban/current`, each only while that
board exists and is not archived, else `default`. `HERMES_KANBAN_DB` pins the file itself (what the
dispatcher gives a worker) unless `--board` names one. `<root>` is `HERMES_KANBAN_HOME` or the data root
above any profile: the board is shared by every profile on purpose.
"""

import json
import re
import shutil
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermes.core.fs import FileLock, atomic_write
from hermes.store.kanban import open_board

DEFAULT = "default"
_SLUG = re.compile(r"[a-z0-9][a-z0-9\-_]{0,63}")


class BoardError(ValueError):
    """A slug that cannot name a board; the message is `main`'s."""


class MissingBoard(BoardError):
    """No active board with that slug."""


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


def required_slug(raw: str) -> str:
    slug = slug_of(raw)
    if not slug:
        raise BoardError("board slug is required")
    return slug


@dataclass(frozen=True)
class Board:
    slug: str
    name: str
    archived: bool = False
    meta: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Boards:
    root: Path
    environ: Mapping[str, str]

    @classmethod
    def at(cls, data_root: Path, environ: Mapping[str, str]) -> Boards:
        override = environ.get("HERMES_KANBAN_HOME", "").strip()
        return cls(Path(override).expanduser() if override else data_root, environ)

    def lock(self) -> FileLock:
        """Serialize directory changes with edits. The lock stays outside any directory we rename."""
        folder = self.root / "kanban"
        folder.mkdir(parents=True, exist_ok=True)
        return FileLock(folder / "boards.lock")

    def directory(self, slug: str) -> Path:
        return self.root / "kanban" / "boards" / slug

    def exists(self, slug: str) -> bool:
        return slug == DEFAULT or (self.directory(slug) / "board.json").exists()

    def board(self, slug: str) -> Board:
        meta: dict[str, object] = {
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
        return slug if slug and self.exists(slug) and not self.board(slug).archived else DEFAULT

    def resolve(self, requested: str | None) -> str:
        """A named board must still be live. Never redirect a stale edit to the current board."""
        slug = self.current() if requested is None else slug_of(requested)
        if not slug:
            raise BoardError("a board name cannot be blank")
        if not self.exists(slug) or self.board(slug).archived:
            raise MissingBoard(f"no active board {slug!r}")
        return slug

    def database(self, slug: str, *, explicit: bool) -> Path:
        pin = self.environ.get("HERMES_KANBAN_DB", "").strip()
        if pin and not explicit:
            return Path(pin).expanduser()
        return self.root / "kanban.db" if slug == DEFAULT else self.directory(slug) / "kanban.db"

    def files(self, slug: str) -> Path:
        """Scratch, log and attachment directories follow the board through a rename."""
        return self.root / "kanban" if slug == DEFAULT else self.directory(slug)

    def workspaces(self, slug: str, *, explicit: bool = False) -> Path:
        pin = self.environ.get("HERMES_KANBAN_WORKSPACES_ROOT", "").strip()
        return Path(pin).expanduser() if pin and not explicit else self.files(slug) / "workspaces"

    def attachments(self, slug: str, *, explicit: bool = False) -> Path:
        pin = self.environ.get("HERMES_KANBAN_ATTACHMENTS_ROOT", "").strip()
        return Path(pin).expanduser() if pin and not explicit else self.files(slug) / "attachments"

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
        with self.lock():
            return self._write_meta(required_slug(slug), changes)

    def _write_meta(
        self, slug: str, changes: Mapping[str, str | None], *, archived: bool | None = None
    ) -> dict[str, object]:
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
            if not isinstance(raw, dict):
                raise BoardError(f"{path} must hold a JSON object")
            meta.update({str(k): v for k, v in raw.items()}, slug=slug)
        except FileNotFoundError:
            pass
        except json.JSONDecodeError as error:
            raise BoardError(f"cannot read {path}: {error}") from error
        if archived is not None:
            meta["archived"] = archived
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
        atomic_write(path, json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
        return {**meta, "db_path": str(self.database(slug, explicit=True))}

    def switch(self, slug: str) -> Path:
        """Make a live board the current one."""
        with self.lock():
            selected = self.resolve(slug)
            path = self.root / "kanban" / "current"
            atomic_write(path, selected + "\n")
            return path

    def create(self, raw: str, changes: Mapping[str, str | None], *, switch: bool = False) -> Board:
        """Explicit creation can reuse an archived slug. Its old data remains in the archive."""
        slug = required_slug(raw)
        with self.lock():
            path = self.database(slug, explicit=True)
            path.parent.mkdir(parents=True, exist_ok=True)
            open_board(path).close()
            self._write_meta(slug, changes, archived=False)
            if switch:
                self.switch(slug)
            return self.board(slug)

    def remove(self, raw: str, *, permanent: bool = False) -> Path | None:
        """Move the whole board, including its attachments. Leave a marker so stale clients
        cannot bring an empty board back just by trying to open it (#43243)."""
        slug = required_slug(raw)
        if slug == DEFAULT:
            raise BoardError("the 'default' board cannot be removed")
        with self.lock():
            folder = self.directory(slug)
            if not self.exists(slug) or folder.is_symlink():
                raise MissingBoard(f"board {slug!r} does not exist")
            current = self.current() == slug
            target = None
            if permanent:
                shutil.rmtree(folder)
            else:
                self.resolve(slug)
                archive = folder.parent / "_archived"
                archive.mkdir(exist_ok=True)
                stem = f"{slug}-{int(time.time())}"
                target = archive / stem
                suffix = 0
                while target.exists():
                    suffix += 1
                    target = archive / f"{stem}-{suffix}"
                prior = self.board(slug)
                folder.rename(target)
                display = {
                    key: value
                    for key in ("name", "description", "icon", "color", "default_workdir", "project_id")
                    if isinstance(value := prior.meta.get(key), str)
                }
                self._write_meta(slug, display, archived=True)
            if current:
                (self.root / "kanban" / "current").unlink(missing_ok=True)
            return target
