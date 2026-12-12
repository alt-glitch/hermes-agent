"""write_file: replace a file's whole content, atomically, keeping its BOM and line endings.

An existing file is replaced only when this conversation holds its current bytes (`ledger`); the
write itself (`write_text`) is shared with patch: surrogate and syntax refusals, BOM/CRLF kept,
atomic publish, sha256 verification, then the lint verdict."""

import hashlib
import itertools
import os
import re
import threading
import uuid
from collections.abc import Generator, Mapping
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from typing import Any

from hermes.core import fs
from hermes.tools.files import ledger as ledger
from hermes.tools.files import lint as lint
from hermes.tools.files.paths import before_write, dumps, error, nt_namespace_error, resolve, write_block_error, wrote
from hermes.tools.registry.types import ToolContext

_LONE_SURROGATE = re.compile(r"[\ud800-\udfff]")
_BOM = "\ufeff"
_UNCHANGED_STATUS = ("File unchanged since last read. The content from the earlier read_file result in this "
                     "conversation is still current — refer to that instead of re-reading.")


@dataclass(frozen=True, slots=True)
class Written:
    """One write's outcome: the result fields in the order the model sees them, plus the written sha."""
    bytes_written: int = 0
    verified: bool | None = None
    lint: dict[str, Any] | None = None
    error: str | None = None
    sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        if self.error is not None:
            return {"bytes_written": 0, "dirs_created": False, "error": self.error}
        out = {"bytes_written": self.bytes_written, "dirs_created": True, "verified": self.verified,
               "lint": self.lint}
        return {k: v for k, v in out.items() if v is not None}


def line_ending(sample: str) -> str | None:
    """The ending the text's head uses (CRLF wins if any line has it); None for a single line."""
    head = sample[:4096]
    return "\r\n" if "\r\n" in head else "\n" if "\n" in head else None


def with_ending(text: str, ending: str) -> str:
    """Every line break in *text* (CRLF, CR or LF) as *ending*."""
    lf = text.replace("\r\n", "\n").replace("\r", "\n")
    return lf.replace("\n", "\r\n") if ending == "\r\n" else lf


def _probe(path: str) -> tuple[bool, str | None]:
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


# Only overlapping edits need to wait. Fixed stripes keep the lock table bounded for long-lived
# gateways and avoid leaving files in a user's project. All multi-file calls lock in the same order.
_EDIT_LOCKS = tuple(threading.RLock() for _ in range(128))


@contextmanager
def editing(*paths: str) -> Generator[None]:
    with ExitStack() as held:
        for i in sorted({hash(os.path.normcase(path)) % len(_EDIT_LOCKS) for path in paths}):
            held.enter_context(_EDIT_LOCKS[i])
        yield


def _create(path: str, data: bytes) -> None:
    """Publish a complete new file without replacing a name another writer just claimed."""
    staged = os.path.join(os.path.dirname(path), f".hermes-{uuid.uuid4().hex}.tmp")
    fs.atomic_write(staged, data)
    try:
        os.link(staged, path)
    finally:
        with suppress(OSError):
            os.unlink(staged)


def refusal(path: str, content: str) -> str | None:
    if m := _LONE_SURROGATE.search(content):
        return (f"Refusing to write '{path}': content contains a lone surrogate character "
                f"({m.group(0)!r}) that cannot be encoded as UTF-8. The file was NOT created or modified.")
    return lint.refusal(path, content)


def binary_refusal(path: str, *, existing: bool) -> str | None:
    """Text cannot create Office containers or SQLite journals, or safely update a binary."""
    from hermes.tools.files.read import binary_extension

    suffix = os.path.splitext(path)[1].lower()
    if suffix in {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".odp", ".ods"}:
        return f"Refusing to write plain text to binary document '{path}' ({suffix})."
    if binary_extension(path) and suffix.endswith(("-wal", "-shm", "-journal")):
        return f"Refusing to write plain text to binary SQLite sidecar '{path}' ({suffix})."
    if existing and (binary_extension(path) or suffix == ".pdf"):
        return f"Refusing to overwrite existing binary file '{path}' ({suffix}) with plain text."
    return None


def write_text(path: str, content: str, ctx: ToolContext, *, create: bool = False) -> Written:
    """Write *content* to absolute *path* the way both edit tools do; never raises for I/O."""
    if refused := refusal(path, content):
        return Written(error=refused)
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
        return Written(error=f"Failed to write file: {e.strerror or e}: {e.filename or path}")
    sha = hashlib.sha256(data).hexdigest()
    on_disk = ledger.version(path)
    if on_disk is not None and on_disk[-1].hex() != sha:
        return Written(error=(f"Post-write verification failed for {path}: on-disk content hash differs from the "
                              "intended write. The write did not persist correctly — re-read the file and retry."))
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


def _arg_error(args: Mapping[str, Any]) -> str | None:
    if not args.get("path") or not isinstance(args.get("path"), str):
        return "write_file: missing required field 'path'. Re-emit the tool call with both 'path' and 'content' set."
    if "content" not in args:
        return ("write_file: missing required field 'content'. The tool call included a path but no content argument "
                "— this is almost always a dropped-arg bug under context pressure. Re-emit the tool call with the "
                "full content payload, or use execute_code with hermes_tools.write_file() for very large files.")
    if not isinstance(args["content"], str):
        return f"write_file: 'content' must be a string, got {type(args['content']).__name__}."
    return None


def write_file(args: Mapping[str, Any], ctx: ToolContext) -> str:
    before_write("write_file", args.get("path"), ctx)
    if bad := _arg_error(args):
        return error(bad)
    raw, content = args["path"], args["content"]
    if blocked := nt_namespace_error(raw, "Write"):
        return error(blocked)
    path = resolve(raw, ctx)
    resolved = str(path)
    if blocked := write_block_error(raw, path, ctx) or binary_refusal(resolved, existing=path.is_file()):
        return error(blocked)
    if _display_text(content):
        return error("Refusing to write internal read_file display text as file content. Strip read_file "
                     "line-number prefixes or reconstruct the intended file contents before writing.")
    with editing(resolved):
        return _overwrite(raw, resolved, content, ctx)


def _overwrite(raw: str, resolved: str, content: str, ctx: ToolContext) -> str:
    if reason := ledger.overwrite_blocker(ctx, resolved):
        return dumps({"error": (
            f"Refusing to overwrite {raw}: {reason} The file was NOT modified. Reload the current contents with "
            "read_file (every page, for a file that needs offset/limit), merge the requested change, then call "
            "write_file again. For small edits, prefer patch so existing unrelated changes are preserved."),
            "stale_write_blocked": True, "path": raw, "resolved_path": resolved})
    written = write_text(resolved, content, ctx)
    out = written.to_dict()
    out["resolved_path"] = resolved
    if written.error:
        ledger.forget_served(ctx, resolved)
    else:
        out["files_modified"] = [resolved]
        ledger.note_write(ctx, resolved, written.sha256)
        wrote(resolved, ctx)
    return dumps(out)
