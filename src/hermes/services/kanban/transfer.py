"""Command-line names and presentation for portable board archives."""

import json
import sys
from pathlib import Path

from hermes.kanban import transfer
from hermes.services.kanban.listing import Request


def export_command(request: Request) -> int:
    try:
        args = request.args
        slug = request.boards.resolve(args.slug or request.board)
        base = str(Path(args.output or slug).expanduser()).removesuffix(".tar.gz").removesuffix(".tgz")
        data = transfer.export_board(
            request.boards, slug, Path(base + ".tar.gz"), attachments=not args.no_attachments, logs=args.include_logs,
        )
    except transfer.ERRORS as error:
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
        args = request.args
        data = transfer.import_board(
            request.boards, Path(args.archive).expanduser(), as_slug=args.as_slug, switch=args.switch,
        )
    except transfer.ERRORS as error:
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
