"""write_file: replace a file's whole content, atomically, keeping its BOM and line endings.

An existing file is replaced only when this conversation holds its current bytes (`ledger`); the
write itself (`write_text`) is shared with patch: surrogate and syntax refusals, BOM/CRLF kept,
atomic publish, sha256 verification, then the lint verdict."""

import hashlib
import itertools
import os
import re
import uuid
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from hermes.core import fs
from hermes.core.edits import FileEdit
from hermes.tools.files import ledger as ledger
from hermes.tools.files import lint as lint
from hermes.tools.files.paths import before_write, dumps, error, nt_namespace_error, resolve, write_block_error, wrote
from hermes.tools.files.read import binary_extension
from hermes.tools.files.review import Review
from hermes.tools.files.routing import route
from hermes.tools.files.write_lock import editing
from hermes.tools.registry.types import ToolContext

_LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")
_BOM = "\ufeff"
_UNCHANGED_STATUS = ("File unchanged since last read. The content from the earlier read_file result in this "
                     "conversation is still current — refer to that instead of re-reading.")


@dataclass(frozen=True, slots=True)
class Written:
    """One write's outcome: the result fields in the order the model sees them, plus the written sha."""
    bytes_written: int
    verified: bool | None
    lint: dict[str, str]
    sha256: str

    def to_dict(self) -> dict[str, object]:
        out = {"bytes_written": self.bytes_written, "dirs_created": True, "verified": self.verified,
               "lint": self.lint}
        return {k: v for k, v in out.items() if v is not None}


@dataclass(frozen=True, slots=True)
class Refused:
    error: str

    def to_dict(self) -> dict[str, object]:
        return {"bytes_written": 0, "dirs_created": False, "error": self.error}


def line_ending(sample: str) -> str | None:
    """The ending the text's head uses (CRLF wins if any line has it); None for a single line."""
    head = sample[:4096]
    return "\r\n" if "\r\n" in head else "\n" if "\n" in head else None


def with_ending(text: str, ending: str) -> str:
    """Every line break in *text* (CRLF, CR or LF) as *ending*."""
    lf = text.replace("\r\n", "\n").replace("\r", "\n")
    return lf.replace("\n", "\r\n") if ending == "\r\n" else lf


def _probe(path: Path) -> tuple[bool, str | None]:
    """(has BOM, current text) of an existing regular file; (False, None) when there is none."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except (FileNotFoundError, NotADirectoryError):
        return False, None
    with os.fdopen(fd, "rb") as fh:
        if not os.path.isfile(path):
            return False, None
        raw = fh.read()
    return raw.startswith(b"\xef\xbb\xbf"), raw.decode("utf-8", "replace")


def _create(path: Path, data: bytes) -> None:
    """Publish a complete new file without replacing a name another writer just claimed."""
    staged = os.path.join(os.path.dirname(path), f".hermes-{uuid.uuid4().hex}.tmp")
    fs.atomic_write(staged, data)
    try:
        os.link(staged, path)
    finally:
        with suppress(OSError):
            os.unlink(staged)


def refusal(path: Path, content: str) -> str | None:
    if m := _LONE_SURROGATE.search(content):
        return (f"Refusing to write '{path}': content contains a lone surrogate character "
                f"({m.group(0)!r}) that cannot be encoded as UTF-8. The file was NOT created or modified.")
    return lint.refusal(path, content)


def binary_refusal(path: Path, *, existing: bool) -> str | None:
    """Text cannot create Office containers or SQLite journals, or safely update a binary."""
    suffix = os.path.splitext(path)[1].lower()
    if suffix in {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".odp", ".ods"}:
        return f"Refusing to write plain text to binary document '{path}' ({suffix})."
    if binary_extension(str(path)) and suffix.endswith(("-wal", "-shm", "-journal")):
        return f"Refusing to write plain text to binary SQLite sidecar '{path}' ({suffix})."
    if existing and (binary_extension(str(path)) or suffix == ".pdf"):
        return f"Refusing to overwrite existing binary file '{path}' ({suffix}) with plain text."
    return None


def record_edit(ctx: ToolContext, path: Path, before: str, after: str, *, host: bool) -> None:
    """Count changed lines before any follow-up tool can change the file."""
    if not ctx.edited or before == after or len(before) + len(after) > 1024 * 1024:
        return
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    common = sum(block.size for block in SequenceMatcher(None, old, new).get_matching_blocks())
    ctx.edited(FileEdit(str(path), len(new) - common, len(old) - common, host))


def write_text(path: Path, content: str, ctx: ToolContext, *, create: bool = False) -> Written | Refused:
    """Write *content* to absolute *path* the way both edit tools do; never raises for I/O."""
    if refused := refusal(path, content):
        return Refused(error=refused)
    has_bom, before = (False, None) if create else _probe(path)
    if before and line_ending(before) == "\r\n":
        content = with_ending(content, "\r\n")
    if has_bom and not content.startswith(_BOM):
        content = _BOM + content
    data = content.encode("utf-8", "surrogateescape")
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if create:
            _create(path, data)
        else:
            fs.atomic_write(path, data)
    except OSError as e:
        return Refused(error=f"Failed to write file: {e.strerror or e}: {e.filename or path}")
    sha = hashlib.sha256(data).hexdigest()
    on_disk = ledger.version(str(path))
    if on_disk is not None and on_disk[-1].hex() != sha:
        return Refused(error=(f"Post-write verification failed for {path}: on-disk content hash differs from the "
                              "intended write. The write did not persist correctly — re-read the file and retry."))
    record_edit(ctx, path, before or "", content, host=True)
    ext = os.path.splitext(path)[1].lower()
    return Written(bytes_written=len(data), verified=True if on_disk is not None else None, sha256=sha,
                   lint=lint.verdict(path, before if ext in lint.INPROC else None, content, ctx))


def _display_text(content: str) -> bool:
    """read_file's own output (the unchanged stub, or `N|` rows) is never meant as file bytes."""
    stripped = content.strip()
    if stripped and _UNCHANGED_STATUS in stripped and len(stripped) <= 2 * len(_UNCHANGED_STATUS):
        return True
    lines = [line for line in content.splitlines() if line.strip()]
    numbered = [int(prefix) for prefix, sep, _ in (line.lstrip().partition("|") for line in lines)
                if sep and prefix.isdigit()]
    if len(lines) < 2 or len(numbered) < 2 or len(numbered) / len(lines) < 0.6:
        return False
    return sum(1 for a, b in itertools.pairwise(numbered) if b == a + 1) >= len(numbered) - 1


def _arg_error(args: Mapping[str, object]) -> str | None:
    if not args.get("path") or not isinstance(args.get("path"), str):
        return "write_file: missing required field 'path'. Re-emit the tool call with both 'path' and 'content' set."
    if "content" not in args:
        return ("write_file: missing required field 'content'. The tool call included a path but no content argument "
                "— this is almost always a dropped-arg bug under context pressure. Re-emit the tool call with the "
                "full content payload, or use execute_code with hermes_tools.write_file() for very large files.")
    if not isinstance(args["content"], str):
        return f"write_file: 'content' must be a string, got {type(args['content']).__name__}."
    return None


def write_file(args: Mapping[str, object], ctx: ToolContext) -> str:
    if bad := _arg_error(args):
        return error(bad)
    raw, content = str(args["path"]), str(args["content"])
    if blocked := nt_namespace_error(raw, "Write"):
        return error(blocked)
    if (result := route("write", args, ctx)) is not None:
        return result
    before_write("write_file", raw, ctx)
    path = resolve(raw, ctx)
    resolved = str(path)
    review = Review()
    if blocked := write_block_error(raw, path, ctx, review) or binary_refusal(path, existing=path.is_file()):
        return error(blocked)
    if _display_text(content):
        return error("Refusing to write internal read_file display text as file content. Strip read_file "
                     "line-number prefixes or reconstruct the intended file contents before writing.")
    if denied := review.local_refusal(ctx):
        return error(denied)
    with editing(resolved):
        return _overwrite(raw, resolved, content, ctx)


def _overwrite(raw: str, resolved: str, content: str, ctx: ToolContext) -> str:
    if reason := ledger.overwrite_blocker(ctx, resolved):
        return dumps({"error": (
            f"Refusing to overwrite {raw}: {reason} The file was NOT modified. Reload the current contents with "
            "read_file (every page, for a file that needs offset/limit), merge the requested change, then call "
            "write_file again. For small edits, prefer patch so existing unrelated changes are preserved."),
            "stale_write_blocked": True, "path": raw, "resolved_path": resolved})
    written = write_text(Path(resolved), content, ctx)
    out = written.to_dict()
    out["resolved_path"] = resolved
    if isinstance(written, Refused):
        ledger.forget_served(ctx, resolved)
    else:
        out["files_modified"] = [resolved]
        ledger.note_write(ctx, resolved, written.sha256)
        wrote(resolved, ctx)
    return dumps(out)
