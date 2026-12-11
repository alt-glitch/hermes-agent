"""`hermes kanban boards export|import`: a whole board as one `.tar.gz`, to move between machines.

The archive (`main`'s format 1, so either build reads the other's) holds one directory named for the board:
`manifest.json` (format, version, provenance, counts), `board.json` (display fields; this machine's workdir and
project dropped), `kanban.db` (a consistent snapshot with this machine's claims, pids, sessions and chat
subscriptions scrubbed), `attachments/<task>/...` unless `--no-attachments`, `logs/<task>.log` with
`--include-logs`. Workspaces never travel. An import always lands as a NEW board (the slug gains `-2`, `-3`
... when taken), so it can never overwrite or merge into one the user has; the archive is untrusted: members
that are not plain files or directories, or that leave the archive's directory, refuse the import.
"""

import json
import shutil
import sys
import tarfile
import tempfile
import time
from importlib import metadata
from pathlib import Path
from typing import Final

from hermes.core.units import epoch_seconds
from hermes.services.kanban import Invocation, _request
from hermes.services.kanban._boards import DEFAULT, Boards, slug_of
from hermes.services.kanban.board_lifecycle import set_archived
from hermes.services.kanban.verbs import Flags
from hermes.store.kanban import open_board
from hermes.store.kanban_writes import adopt_import, scrub_export, snapshot

FORMAT: Final = "hermes-kanban-board"
FORMAT_VERSION: Final = 1


class TransferError(ValueError):
    """An export or import that cannot go ahead; the message is `main`'s."""


def size_text(n: float) -> str:
    """1234567 -> `1.2 MB`."""
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024.0
        if n < 1024:
            return f"{n:.1f} {unit}"
    return f"{n / 1024.0:.1f} TB"


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _copy_files(source: Path, target: Path) -> int:
    """The regular files under `source` (links skipped: a planted link must not pull a stranger file in)."""
    copied = 0
    for entry in sorted(source.rglob("*")) if source.is_dir() else ():
        if entry.is_symlink() or not entry.is_file():
            continue
        destination = target / entry.relative_to(source)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(entry, destination)
        copied += 1
    return copied


def board_meta(boards: Boards, slug: str) -> dict[str, object]:
    """`board.json` over the defaults, as the board list shows it (the slug is the directory's)."""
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
    try:
        raw = json.loads((boards.directory(slug) / "board.json").read_text(encoding="utf-8-sig"))
    except OSError, ValueError:
        raw = None
    if isinstance(raw, dict):
        meta.update({str(k): v for k, v in raw.items()}, slug=slug)
    return meta


def _attachments(boards: Boards, slug: str) -> Path:
    return boards.root / "kanban" / "attachments" if slug == DEFAULT else boards.directory(slug) / "attachments"


def _version() -> str:
    try:
        return metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        return "unknown"


def export_board(
    boards: Boards, board: str | None, output: str, *, attachments: bool = True, logs: bool = False
) -> dict[str, object]:
    """Write the board's archive; returns `main`'s summary (board, archive, size, counts)."""
    slug = slug_of(board) or boards.current()
    if not boards.exists(slug):
        raise TransferError(f"board {slug!r} does not exist")
    database = boards.database(slug, explicit=True)
    if not database.exists():
        raise TransferError(f"board {slug!r} has no database at {database}")
    base = str(Path(output).expanduser()).removesuffix(".tar.gz").removesuffix(".tgz")
    Path(base).parent.mkdir(parents=True, exist_ok=True)
    archive = f"{base}.tar.gz"
    with tempfile.TemporaryDirectory() as scratch:
        staged = Path(scratch) / slug
        staged.mkdir()
        snapshot(database, staged / "kanban.db")
        counts = scrub_export(staged / "kanban.db", epoch_seconds(time.time()))
        meta = board_meta(boards, slug)
        meta.update(default_workdir=None, project_id=None)  # places on this machine
        _write_json(staged / "board.json", meta)
        files = _copy_files(_attachments(boards, slug), staged / "attachments") if attachments else 0
        logged = _copy_files(boards.logs(slug, explicit=True), staged / "logs") if logs else 0
        manifest: dict[str, object] = {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "board": slug,
            "board_name": meta.get("name") or slug,
            "exported_at": int(time.time()),
            "hermes_version": _version(),
            "includes": {"attachments": attachments, "logs": logs},
            "counts": {**counts, "attachment_files": files, "log_files": logged},
        }
        _write_json(staged / "manifest.json", manifest)
        partial = Path(base).parent / f".{Path(base).name}.tar.gz.tmp"
        with tarfile.open(partial, "w:gz", format=tarfile.GNU_FORMAT) as tar:
            tar.add(staged, arcname=slug)
        partial.replace(archive)  # a crash never leaves a cut archive at the name
    return {"board": slug, "archive": archive, "size": Path(archive).stat().st_size, "counts": manifest["counts"]}


def export_command(ctx: Invocation) -> int:
    """`hermes kanban boards export`."""
    request = _request(ctx)
    flags = Flags(request.args)
    boards = request.boards
    try:
        slug = slug_of(flags.text("slug")) or boards.current()
        done = export_board(
            boards,
            slug,
            flags.text("output") or f"{slug}.tar.gz",
            attachments=not flags.flag("no_attachments"),
            logs=flags.flag("include_logs"),
        )
    except (OSError, ValueError) as error:
        print(f"kanban boards export: {error}", file=sys.stderr)
        return 1
    if flags.flag("json"):
        print(json.dumps(done, indent=2, ensure_ascii=False))
        return 0
    counts = done["counts"]
    assert isinstance(counts, dict)
    print(
        f"Exported board {done['board']!r} → {done['archive']}\n"
        f"  Size:        {size_text(float(str(done['size'])))}\n"
        f"  Tasks:       {counts['tasks']}\n"
        f"  Comments:    {counts['task_comments']}\n"
        f"  Attachments: {counts['attachment_files']}\n"
        "Import it with `hermes kanban boards import <archive>`."
    )
    return 0


def _parts(name: str) -> tuple[str, ...]:
    """A member's path, refused when it could land outside the extraction directory."""
    parts = tuple(p for p in name.replace("\\", "/").split("/") if p not in ("", "."))
    if name.startswith(("/", "\\")) or ".." in parts or any(":" in p for p in parts[:1]):
        raise TransferError(f"unsafe path in archive: {name}")
    return parts


def _roots(archive: Path) -> set[str]:
    with tarfile.open(archive, "r:gz") as tar:
        return {p[0] for m in tar.getmembers() if (p := _parts(m.name)) and (len(p) > 1 or m.isdir())}


def _extract(archive: Path, destination: Path) -> None:
    """Plain files and directories only (no links, devices or fifos), through tarfile's `data` filter."""
    with tarfile.open(archive, "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            _parts(member.name)
            if not (member.isfile() or member.isdir()):
                raise TransferError(f"Unsupported archive member type: {member.name}")
        tar.extractall(destination, members=members, filter="data")


def _manifest(root: Path) -> dict[str, object]:
    path = root / "manifest.json"
    if not path.exists():
        raise TransferError("archive is not a Hermes kanban board export (no manifest.json)")
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise TransferError(f"archive manifest is not valid JSON: {error}") from error
    if not isinstance(found, dict) or found.get("format") != FORMAT:
        named = found.get("format") if isinstance(found, dict) else None
        raise TransferError(f"archive is not a Hermes kanban board export (format={named!r})")
    version = found.get("format_version")
    if not isinstance(version, int) or version > FORMAT_VERSION:
        raise TransferError(
            f"archive format version {version!r} is newer than this Hermes understands (max {FORMAT_VERSION})"
            " — update Hermes and retry"
        )
    return {str(k): v for k, v in found.items()}


def _free_slug(boards: Boards, wanted: str) -> str:
    """`wanted`, else the first free `<wanted>-N` (`default` always exists: its export lands as `default-2`)."""
    if not boards.exists(wanted):
        return wanted
    stem, n = wanted[:58].rstrip("-_") or "board", 2
    while boards.exists(f"{stem}-{n}"):
        n += 1
    return f"{stem}-{n}"


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def import_board(boards: Boards, archive_path: str, slug: str | None, *, activate: bool) -> dict[str, object]:
    """Land the archive as a new board; returns `main`'s summary."""
    archive = Path(archive_path).expanduser()
    if not archive.exists():
        raise FileNotFoundError(f"archive not found: {archive}")
    roots = _roots(archive)
    if len(roots) != 1:
        raise TransferError("a kanban board archive must contain exactly one top-level directory")
    (top,) = roots
    with tempfile.TemporaryDirectory() as scratch:
        _extract(archive, Path(scratch))
        extracted = Path(scratch) / top
        manifest = _manifest(extracted)
        staged = extracted / "kanban.db"
        if not staged.is_file():
            raise TransferError("archive is missing kanban.db")
        requested = slug_of(slug or _text(manifest.get("board")) or top)
        if not requested:
            raise TransferError("cannot determine a board name from the archive — pass one explicitly with --as <slug>")
        target = _free_slug(boards, requested)
        try:
            meta = json.loads((extracted / "board.json").read_text(encoding="utf-8-sig"))
        except OSError, ValueError:
            meta = {}
        meta = meta if isinstance(meta, dict) else {}
        open_board(staged).close()  # upgraded to this schema before it is adopted
        home = boards.directory(target)
        now = epoch_seconds(time.time())
        adopted = adopt_import(staged, target, home / "attachments", now, extracted / "attachments")
        home.mkdir(parents=True, exist_ok=True)
        shutil.move(staged, home / "kanban.db")
        for tree in ("attachments", "logs"):
            if (extracted / tree).is_dir():
                shutil.move(extracted / tree, home / tree)
    name = _text(meta.get("name")) or _text(manifest.get("board_name")) or target
    fields = {key: _text(meta.get(key)) for key in ("description", "icon", "color")}
    boards.write_meta(target, {"name": name, **fields})
    set_archived(boards, target, False)
    if activate:
        boards.switch(target)
    return {
        "board": target,
        "requested_board": requested,
        "renamed": target != requested,
        "name": name,
        "path": str(home),
        "db_path": str(boards.database(target, explicit=True)),
        "source": {k: manifest.get(k) for k in ("board", "exported_at", "hermes_version")},
        "counts": adopted.counts,
        "attachments_restored": adopted.attachments,
        "tasks_parked": adopted.parked,
        "warnings": list(adopted.warnings),
        "activated": activate,
    }


def import_command(ctx: Invocation) -> int:
    """`hermes kanban boards import`."""
    request = _request(ctx)
    flags = Flags(request.args)
    try:
        done = import_board(
            request.boards, flags.text("archive") or "", flags.text("as_slug"), activate=flags.flag("switch")
        )
    except (OSError, ValueError, tarfile.TarError, EOFError) as error:
        print(f"kanban boards import: {error}", file=sys.stderr)
        return 1
    if flags.flag("json"):
        print(json.dumps(done, indent=2, ensure_ascii=False))
        return 0
    counts = done["counts"]
    assert isinstance(counts, dict)
    print(f"Imported board {done['board']!r} ({done['name']}).")
    if done["renamed"]:
        print(f"  Renamed from {done['requested_board']!r} — that slug was taken.")
    print(f"  Path:  {done['path']}\n  Tasks: {counts['tasks']}")
    warnings = done["warnings"]
    for warning in warnings if isinstance(warnings, list) else ():
        print(f"  Note:  {warning}")
    if done["activated"]:
        print(f"  Active board is now {done['board']!r}.")
    else:
        print(f"  Switch to it with `hermes kanban boards switch {done['board']}`.")
    return 0


__all__ = [
    "FORMAT",
    "FORMAT_VERSION",
    "TransferError",
    "export_board",
    "export_command",
    "import_board",
    "import_command",
]
