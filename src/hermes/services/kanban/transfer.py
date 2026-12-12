"""Portable board archives. Publish a new board only after its database and files agree."""

import json
import os
import shutil
import sqlite3
import stat
import sys
import tarfile
import tempfile
import time
import zlib
from collections.abc import Mapping
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any

from hermes.kanban.boards import DEFAULT, Boards, required_slug
from hermes.services.kanban.listing import Request
from hermes.store.kanban_transfer import transfer

_FORMAT = "hermes-kanban-board"
_VERSION = 1
_ERRORS = (ValueError, OSError, sqlite3.Error, tarfile.TarError, zlib.error, EOFError)


def _write(path: Path, data: Mapping[str, object]) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _meta(slug: str, name: str, data: Mapping[str, object]) -> dict[str, object]:
    return {
        "slug": slug, "name": name, "description": str(data.get("description") or ""),
        "icon": str(data.get("icon") or ""), "color": str(data.get("color") or ""),
        "default_workdir": None, "project_id": None, "archived": False,
        "created_at": data.get("created_at") or int(time.time()),
    }


def _files(source: Path, target: Path) -> int:
    count = 0
    if source.is_symlink() or not source.is_dir():
        return count
    for entry in source.rglob("*"):
        info = entry.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            continue
        dest = target / entry.relative_to(source)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(entry, dest, follow_symlinks=False)
        count += 1
    return count


def _anonymous(member: tarfile.TarInfo) -> tarfile.TarInfo:
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    return member


def _export(request: Request) -> dict[str, Any]:
    args, boards = request.args, request.boards
    slug = boards.resolve(args.slug or request.board)
    source = boards.database(slug, explicit=True)
    if not source.is_file():
        raise ValueError(f"board {slug!r} has no database at {source}")
    board = boards.board(slug)
    base = str(Path(args.output or slug).expanduser()).removesuffix(".tar.gz").removesuffix(".tgz")
    output = Path(base + ".tar.gz")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / slug
        stage.mkdir()
        counts = transfer(source, stage).counts
        counts["attachment_files"] = 0 if args.no_attachments else _files(
            boards.attachments(slug, explicit=True), stage / "attachments"
        )
        counts["log_files"] = _files(boards.files(slug) / "logs", stage / "logs") if args.include_logs else 0
        _write(stage / "board.json", _meta(slug, board.name, board.meta))
        _write(stage / "manifest.json", {
            "format": _FORMAT, "format_version": _VERSION, "board": slug, "board_name": board.name,
            "exported_at": int(time.time()), "hermes_version": metadata.version("hermes-agent"),
            "includes": {"attachments": not args.no_attachments, "logs": args.include_logs}, "counts": counts,
        })
        with tempfile.TemporaryDirectory(dir=output.parent) as publishing:
            archive = Path(publishing) / output.name
            with tarfile.open(archive, "w:gz") as tar:
                tar.add(stage, arcname=slug, filter=_anonymous)
            archive.chmod(0o600)
            archive.replace(output)
    return {"board": slug, "archive": str(output), "size": output.stat().st_size, "counts": counts}


def _unpack(archive: Path, stage: Path) -> str:
    if not archive.is_file():
        raise FileNotFoundError(f"archive not found: {archive}")
    root = None
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            name = PurePosixPath(member.name)
            parts = name.parts
            if (not parts or name.is_absolute() or ".." in parts or "\\" in member.name or ":" in member.name
                    or not (member.isdir() or member.isreg())):
                raise ValueError(f"unsafe archive member {member.name!r}")
            if root and root != parts[0]:
                raise ValueError("a kanban board archive must contain exactly one top-level directory")
            root = parts[0]
            if member.isdir():
                continue
            # Never admit WAL, journal or other sidecars alongside an untrusted sqlite database.
            relative = parts[1:]
            if not ((len(relative) == 1 and relative[0] in {"kanban.db", "manifest.json", "board.json"})
                    or (len(relative) > 1 and relative[0] in {"attachments", "logs"})):
                raise ValueError(f"unexpected board archive member {member.name!r}")
            dest = stage.joinpath(*relative)
            dest.parent.mkdir(parents=True, exist_ok=True)
            stream = tar.extractfile(member)
            if stream is None:
                raise ValueError(f"unreadable board archive member {member.name!r}")
            with stream, dest.open("xb") as output:
                shutil.copyfileobj(stream, output)
    if not root:
        raise ValueError("a kanban board archive must contain exactly one top-level directory")
    return root


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _available(boards: Boards, preferred: str) -> str:
    slug, number = preferred, 2
    while slug == DEFAULT or os.path.lexists(boards.directory(slug)):
        slug = f"{preferred[:58].rstrip('-_')}-{number}"
        number += 1
    return slug


def _import(request: Request) -> dict[str, Any]:
    args, boards = request.args, request.boards
    archive = Path(args.archive).expanduser()
    parent = boards.directory(DEFAULT).parent
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".import-", dir=parent) as tmp:
        stage = Path(tmp) / "board"
        stage.mkdir()
        root = _unpack(archive, stage)
        manifest = _read(stage / "manifest.json")
        if manifest.get("format") != _FORMAT:
            raise ValueError("archive is not a Hermes kanban board export")
        if manifest.get("format_version") != _VERSION:
            raise ValueError(f"unsupported board archive format version {manifest.get('format_version')!r}")
        if not (stage / "kanban.db").is_file():
            raise ValueError("archive is missing kanban.db")
        requested = required_slug(str(args.as_slug or manifest.get("board") or root))
        slug = _available(boards, requested)
        target = boards.directory(slug)
        meta = _read(stage / "board.json")
        name = str(meta.get("name") or manifest.get("board_name") or slug)
        source = Path(tmp) / "source.db"
        (stage / "kanban.db").rename(source)
        result = transfer(source, stage, target=target)
        (stage / "manifest.json").unlink()
        _write(stage / "board.json", _meta(slug, name, meta))
        stage.rename(target)
    if args.switch:
        boards.switch(slug)
    warnings = []
    if result.missing:
        warnings.append(f"{result.missing} attachment record(s) dropped — the files were not in the archive")
    if result.parked:
        warnings.append(f"{len(result.parked)} task(s) moved to triage — their workspace was a directory or git "
                        "worktree on the exporting machine and needs to be pointed somewhere on this one")
    return {
        "board": slug, "requested_board": requested, "renamed": slug != requested, "name": name,
        "path": str(target), "db_path": str(target / "kanban.db"),
        "source": {key: manifest.get(key) for key in ("board", "exported_at", "hermes_version")},
        "counts": result.counts, "attachments_restored": result.counts["task_attachments"],
        "tasks_parked": len(result.parked), "warnings": warnings, "activated": bool(args.switch),
    }


def export_command(request: Request) -> int:
    try:
        data = _export(request)
    except _ERRORS as error:
        print(f"kanban boards export: {error}", file=sys.stderr)
        return 1
    if request.args.json:
        print(json.dumps(data, indent=2))
    else:
        from hermes.agent.checkpoints.maintenance import format_bytes

        counts = data["counts"]
        print(f"Exported board {data['board']!r} → {data['archive']}\n"
              f"  Size:        {format_bytes(data['size'])}\n"
              f"  Tasks:       {counts['tasks']}\n"
              f"  Comments:    {counts['task_comments']}\n"
              f"  Attachments: {counts['attachment_files']}\n"
              "Import it with `hermes kanban boards import <archive>`.")
    return 0


def import_command(request: Request) -> int:
    try:
        data = _import(request)
    except _ERRORS as error:
        print(f"kanban boards import: {error}", file=sys.stderr)
        return 1
    if request.args.json:
        print(json.dumps(data, indent=2))
        return 0
    print(f"Imported board {data['board']!r} ({data['name']}).")
    if data["renamed"]:
        print(f"  Renamed from {data['requested_board']!r} — that slug was taken.")
    print(f"  Path:  {data['path']}\n  Tasks: {data['counts']['tasks']}")
    for warning in data["warnings"]:
        print(f"  Note:  {warning}")
    if data["activated"]:
        print(f"  Active board is now {data['board']!r}.")
    else:
        print(f"  Switch to it with `hermes kanban boards switch {data['board']}`.")
    return 0
