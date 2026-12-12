"""read_file: a numbered page of a text file, a directory listing, or the refusal that says why not.

Guard order (old `read_file_tool`): namespace prefix, device path, FIFO/socket, denylist, directory,
binary extension, unchanged-region stub, the read itself; then the char budget, redaction and the
ledger entry the write guard consults."""

import os
import re
import stat
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.config.views import ConfigRoot, ToolOutputSection
from hermes.core.scalars import parse_int
from hermes.tools.files import ledger as ledger
from hermes.tools.files import page as page
from hermes.tools.files.paths import (
    dumps,
    error,
    expand,
    is_blocked_device,
    nt_namespace_error,
    read_block_error,
    redact_file_text,
    resolve,
)
from hermes.tools.files.routing import route
from hermes.tools.registry.types import ToolContext

BINARY_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".tiff", ".tif",
    ".mp4", ".mov", ".avi", ".mkv", ".webm", ".wmv", ".flv", ".m4v", ".mpeg", ".mpg",
    ".mp3", ".wav", ".ogg", ".flac", ".aac", ".m4a", ".wma", ".aiff", ".opus",
    ".zip", ".tar", ".gz", ".bz2", ".7z", ".rar", ".xz", ".z", ".tgz", ".iso",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".a", ".obj", ".lib", ".app", ".msi", ".deb", ".rpm",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp",
    ".ttf", ".otf", ".woff", ".woff2", ".eot",
    ".pyc", ".pyo", ".class", ".jar", ".war", ".ear", ".node", ".wasm", ".rlib",
    ".sqlite", ".sqlite3", ".db", ".mdb", ".idx",
    ".psd", ".ai", ".eps", ".sketch", ".fig", ".xd", ".blend", ".3ds", ".max",
    ".swf", ".fla", ".lockb", ".dat", ".data"})
_SQLITE_SIDECAR = re.compile(r"\.(db|sqlite|sqlite3)-(wal|shm|journal)$")
_SPECIAL_KINDS = ((stat.S_ISFIFO, "a FIFO (named pipe)"), (stat.S_ISSOCK, "a socket"),
                  (stat.S_ISCHR, "a character device"), (stat.S_ISBLK, "a block device"))
_GUTTER = re.compile(r"^\d+\|", re.MULTILINE)
_CONFLICT_OPEN = re.compile(r"^\s*\d+\|<<<<<<< ", re.MULTILINE)
_CONFLICT_CLOSE = re.compile(r"^\s*\d+\|>>>>>>> ", re.MULTILINE)
_LARGE_FILE_BYTES = 512_000
_LISTING_MAX = 500
_UNCHANGED = ("File unchanged since last read. The content from the earlier read_file result in this conversation "
              "is still current — refer to that instead of re-reading.")


def binary_extension(path: str) -> str | None:
    """The lower-cased suffix when it names a binary format (a SQLite sidecar counts as its database)."""
    suffix = os.path.splitext(path)[1].lower()
    if _SQLITE_SIDECAR.search(path.lower()):
        return suffix
    return suffix if suffix in BINARY_EXTENSIONS else None


@dataclass(frozen=True, slots=True)
class Limits:
    lines: int
    length: int
    characters: int

    @classmethod
    def of(cls, ctx: ToolContext) -> Limits:
        output = ctx.config.view(ToolOutputSection)
        budget = ctx.config.view(ConfigRoot).file_read_max_chars
        return cls(max(1, output.max_lines), max(1, output.max_line_length), budget if budget > 0 else 100_000)


def _pagination(args: Mapping[str, object], max_lines: int) -> tuple[int, int, int | None]:
    """(offset, limit, tail): a negative offset asks for the last N lines; limit still bounds the page."""
    offset = max(1, parse_int(args.get("offset", 1), 1))
    limit = max(1, min(parse_int(args.get("limit", 2000), 2000), max_lines))
    raw = parse_int(args.get("offset", 1), 1)
    return (offset, min(-raw, limit), -raw) if raw < 0 else (offset, limit, None)


def _special_kind(path: Path) -> str | None:
    try:
        mode = os.stat(path).st_mode
    except OSError:
        return None
    if stat.S_ISREG(mode) or stat.S_ISDIR(mode):
        return None
    return next((label for test, label in _SPECIAL_KINDS if test(mode)), "a special (non-regular) file")


def _listing(path: Path, budget: Limits) -> dict[str, object]:
    """`ls -la` for one directory: dirs first, then by name, capped in entries and in whole rows."""
    items = []
    with os.scandir(path) as it:
        for entry in it:
            try:
                st = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            kind = "dir" if stat.S_ISDIR(st.st_mode) else "link" if stat.S_ISLNK(st.st_mode) else \
                "file" if stat.S_ISREG(st.st_mode) else "other"
            items.append((kind, entry.name, st.st_size, time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                          os.readlink(entry.path) if kind == "link" else ""))
    items.sort(key=lambda e: (e[0] != "dir", e[1]))
    dirs = sum(1 for e in items if e[0] == "dir")
    rows = [f"{path}: {len(items)} entries ({dirs} dirs, {len(items) - dirs} other). size  mtime  name"]
    used = len(rows[0])
    for kind, name, size, mtime, target in items[:_LISTING_MAX]:
        display = name + ("/" if kind == "dir" else "") + (f" -> {target}" if kind == "link" else "")
        row = f"{size!s:>10}  {mtime}  {display if display.isprintable() else repr(display)}"
        used += 1 + len(row)
        if used > budget.characters:
            break
        rows.append(row)
    out: dict[str, object] = {"path": str(path), "is_directory": True, "total_entries": len(items),
                              "content": "\n".join(rows)}
    if len(items) > len(rows) - 1:
        out["truncated"] = True
        out["hint"] = (f"Showing {len(rows) - 1} of {len(items)} entries. Use search_files with target='files' and "
                       "a glob to narrow it.")
    return out


def _apply_budget(out: dict[str, Any], offset: int, budget: Limits) -> None:
    """Cut the numbered page at the last whole line within the budget and point at the next offset."""
    max_chars = budget.characters
    lines, kept, used = out["content"].split("\n"), [], 0
    for line in lines:
        if used + len(line) + (1 if kept else 0) > max_chars:
            break
        used += len(line) + (1 if kept else 0)
        kept.append(line)
    if not kept:
        kept = [lines[0][:max_chars]]
    nxt = offset + len(kept)
    out["content"] = "\n".join(kept)
    out["truncated"] = True
    out["truncated_by"] = "bytes"
    out["next_offset"] = nxt
    out["hint"] = (f"Output truncated at the {max_chars:,}-char read budget after {len(kept)} line(s) (showing "
                   f"lines {offset}-{nxt - 1} of {out.get('total_lines', 'unknown')}). Use offset={nxt} to continue.")
    if len(kept[0]) >= max_chars:
        out["truncated_lines"] = True
        out["hint"] += (" Note: the first line alone exceeded the budget and was clamped mid-line; its remainder "
                        "is not retrievable via offset.")


def _stub_or_block(ctx: ToolContext, key: tuple[str, int, int], path: str) -> str:
    """The unchanged-region stub; from the second stub on, a hard refusal (a weak follower loops)."""
    table = ledger.dedup(ctx)
    hits = table.hits[key] = table.hits.get(key, 0) + 1
    if hits >= 2:
        return error(f"BLOCKED: You have called read_file on this exact region {hits + 1} times and the file has "
                     "NOT changed. STOP calling read_file for this path — the content from your earlier read_file "
                     "result in this conversation is still current. Proceed with your task using the information "
                     "you already have.", path=path, already_read=hits + 1, guardrail_refusal=True)
    return dumps({"status": "unchanged", "message": _UNCHANGED, "path": path, "dedup": True,
                  "content_returned": False})


def _refusal(raw: str, ctx: ToolContext) -> tuple[str | None, str]:
    """(answer, resolved path): an answer when the read must not happen as an ordinary page read."""
    if nt := nt_namespace_error(raw, "Read"):
        return error(nt), ""
    if is_blocked_device(expand(raw, ctx)):
        return error(f"Cannot read '{raw}': this is a device file that would block or produce infinite output."), ""
    path = resolve(raw, ctx)
    resolved = str(path)
    if is_blocked_device(resolved):
        return error(f"Cannot read '{raw}': this is a device file that would block or produce infinite output."), ""
    if kind := _special_kind(path):
        return dumps({"success": False, "note": (
            f"'{raw}' is {kind}, not a regular file — reading it would block indefinitely, so no read was "
            "attempted. Use terminal utilities if you need to interact with it.")}), resolved
    if blocked := read_block_error(resolved, path, ctx):
        return error(blocked), resolved
    if os.path.isdir(resolved):
        return dumps(_listing(path, Limits.of(ctx))), resolved
    if suffix := binary_extension(resolved):
        return error(f"Cannot read binary file '{raw}' ({suffix}). Use vision_analyze for images, or terminal "
                     "to inspect binary files."), resolved
    return None, resolved


def _tail_start(path: str, tail: int, max_len: int) -> int:
    return max(1, page.read_page(path, 1, 1, max_len).get("total_lines", 0) - tail + 1)


def read_file(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if (result := route("read", args, ctx)) is not None:
        return result
    raw = args.get("path", "") or ""
    try:
        return _read(raw, args, ctx)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        return error(str(exc))


def _read(raw: str, args: Mapping[str, Any], ctx: ToolContext) -> str:
    budget = Limits.of(ctx)
    offset, limit, tail = _pagination(args, budget.lines)
    max_len = budget.length
    answer, resolved = _refusal(raw, ctx)
    if answer is not None:
        return answer
    if tail is not None:
        offset = _tail_start(resolved, tail, max_len)
    key = (resolved, offset, limit)
    before = ledger.meta(resolved)
    table = ledger.dedup(ctx)
    if not ctx.programmatic and before is not None and table.served.get(key) == before:
        return _stub_or_block(ctx, key, raw)
    out = page.read_page(resolved, offset, limit, max_len)
    if tail is not None and not out.get("error"):
        settled = max(1, out.get("total_lines", 0) - tail + 1)
        if settled != offset:  # the file grew or rotated between the count and the read
            offset, out = settled, page.read_page(resolved, settled, limit, max_len)
            key = (resolved, offset, limit)
    if out.get("error") or out.get("is_binary"):
        return dumps(out)
    return dumps(_finish(out, resolved, resolved, offset, limit, before, ctx))


def _finish(out: dict[str, Any], key: str, resolved: str, offset: int, limit: int,
            before: ledger.Meta | None, ctx: ToolContext, *, remote: ledger.Version | None = None) -> dict[str, Any]:
    """Budget, redaction, advisory hints and the ledger entry for a served page."""
    budget = Limits.of(ctx)
    if len(out["content"]) > budget.characters and not ctx.programmatic:
        _apply_budget(out, offset, budget)
    redacted = False
    if out["content"]:
        shown = redact_file_text(out["content"], resolved, ctx)
        redacted, out["content"] = shown != out["content"], shown
    if ctx.programmatic:
        out["text"] = _GUTTER.sub("", out["content"])
    if out["content"]:
        shown = out["content"]
        opens = len(_CONFLICT_OPEN.findall(shown))
        if conflicts := (min(opens, len(_CONFLICT_CLOSE.findall(shown))) if opens else 0):
            out["conflict_blocks"] = conflicts
            out["_hint"] = (f"{conflicts} unresolved git merge-conflict block(s) (<<<<<<< / ======= / >>>>>>>) in "
                            "this range. Resolve them (keep one side or combine, delete the markers) before editing "
                            "around them.")
    size = out.get("file_size", 0)
    if size > _LARGE_FILE_BYTES and limit > 200 and out.get("truncated"):
        out.setdefault("_hint", f"This file is large ({size:,} bytes). Consider reading only the section you need "
                                "with offset and limit to keep context usage efficient.")
    total = out.get("total_lines", 0)
    end = out["next_offset"] - 1 if out.get("truncated_by") == "bytes" else \
        min(offset + limit - 1, total) if total > 0 else offset + limit - 1
    ledger.note_read(ctx, key, before, limit=limit, partial=offset > 1 or bool(out.get("truncated")),
                     redacted=redacted or bool(out.get("truncated_lines")), start=offset, end=end, total=total,
                     served=not ctx.programmatic, remote=remote)
    return out
