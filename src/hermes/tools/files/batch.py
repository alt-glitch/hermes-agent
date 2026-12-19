"""Validate V4A edits against the files each preceding operation would leave.

Every header goes through the file tools' guards before a read. Resolve directory entries for
moves and deletes, file contents for edits. Publication rechecks the source and creates new names
exclusively, so an external edit during validation cannot silently turn an Add into an overwrite.
"""

import difflib
import hashlib
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from hermes.tools.files import ledger, write
from hermes.tools.files.paths import (
    before_write,
    dumps,
    error,
    expand,
    nt_namespace_error,
    read_block_error,
    redact_file_text,
    resolve,
    write_block_error,
    wrote,
)
from hermes.tools.files.review import Review
from hermes.tools.files.v4a import Kind, Operation, parse
from hermes.tools.files.write_lock import editing
from hermes.tools.registry.types import ToolContext

_LIMIT = 50 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Target:
    op: Operation
    path: Path
    destination: Path | None

    def paths(self) -> tuple[Path, ...]:
        return (self.path,) if self.destination is None else (self.path, self.destination)


def check_header(raw: str) -> None:
    if ".." in raw.replace("\\", "/").split("/"):
        raise ValueError(f"V4A patch header contains '..' traversal: {raw!r}. Use the agent's cwd-relative path "
                         "(no '..') or an absolute path in '*** Update File:' / '*** Add File:' / "
                         "'*** Delete File:' / '*** Move File:' headers.")
    if raw.endswith(("/", "/.")) or raw in ("", "."):
        raise ValueError(f"Expected a file path in patch header: {raw!r}")
    if blocked := nt_namespace_error(raw, "Write"):
        raise ValueError(blocked)


def _path(raw: str, ctx: ToolContext, review: Review, *, entry: bool) -> Path:
    check_header(raw)
    resolved = resolve(raw, ctx)
    if blocked := write_block_error(raw, resolved, ctx, review) or read_block_error(raw, resolved, ctx):
        raise ValueError(blocked)
    if entry:
        name = ctx.workdir / expand(raw, ctx)
        entry_path = name.parent.resolve() / name.name
        if entry_path != resolved and (blocked := write_block_error(raw, entry_path, ctx, review)):
            raise ValueError(blocked)
        return entry_path
    return resolved


def _target(op: Operation, ctx: ToolContext, review: Review) -> Target:
    path = _path(op.path, ctx, review, entry=op.kind != Kind.UPDATE)
    destination = _path(op.destination, ctx, review, entry=True) if op.destination else None
    return Target(op, path, destination)


def _targets(operations: list[Operation], ctx: ToolContext, review: Review) -> list[Target]:
    """A path through a link we will detach cannot be resolved against the original tree."""
    targets: list[Target] = []
    detached: set[Path] = set()
    for op in operations:
        target = _target(op, ctx, review)
        for raw in (op.path, op.destination):
            if raw and detached:
                name = ctx.workdir / expand(raw, ctx)
                if ((op.kind == Kind.UPDATE and name.parent.resolve() / name.name in detached)
                        or any(parent in detached for parent in name.parents)):
                    raise ValueError(f"Patch depends on a symlink removed by an earlier operation: {raw}")
        if op.kind in (Kind.DELETE, Kind.MOVE) and target.path.is_symlink():
            detached.add(target.path)
        targets.append(target)
    return targets


@dataclass(frozen=True, slots=True)
class File:
    """Snapshot for validation and the check immediately before publication."""

    data: bytes = b""
    link: str = ""
    oversized: tuple[int, int, int, int] | None = None

    @property
    def text(self) -> str:
        return self.data.decode("utf-8-sig", "surrogateescape")


def _snapshot(path: Path) -> File | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        return File(link=os.readlink(path))
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("expected a regular file")
    if info.st_size > _LIMIT:
        return File(oversized=(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("expected a regular file")
        data = source.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise ValueError("file grew past the patch read limit")
    if b"\0" in data[:8192]:
        raise ValueError("cannot patch a binary file")
    return File(data)


@dataclass(frozen=True, slots=True)
class Change:
    target: Target
    before: File | None
    after: File | None
    diff: str
    strategies: tuple[str, ...] = ()


def _diff(path: Path, old: str, new: str | None) -> str:
    return "".join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True) if new else [],
                                        fromfile=f"a/{path}", tofile=f"b/{path}" if new is not None else "/dev/null"))


def _changed(target: Target, before: File | None) -> Change:
    op, path, dest = target.op, target.path, target.destination
    if op.kind in (Kind.ADD, Kind.UPDATE) and (refusal := write.binary_refusal(path, existing=before is not None)):
        raise ValueError(refusal)
    if op.kind == Kind.ADD:
        if before is not None:
            raise ValueError("file already exists — use Update File, not Add File")
        lines = op.added()
        text = "\n".join(lines)
        diff = f"--- /dev/null\n+++ b/{path}\n" + "\n".join("+" + line for line in lines)
        return Change(target, None, File(text.encode()), diff)
    if before is None:
        raise ValueError({Kind.DELETE: "file not found for deletion", Kind.MOVE: "source file not found for move",
                          Kind.UPDATE: "file not found"}[op.kind])
    if op.kind == Kind.DELETE:
        diff = _diff(path, before.text, None) or f"# Deleted: {path}"
        return Change(target, before, None, diff)
    if before.oversized:
        raise ValueError(f"File is too large ({before.oversized[2]:,} bytes, limit is {_LIMIT:,}). "
                         "Read a range with offset/limit instead.")
    if op.kind == Kind.MOVE:
        return Change(target, before, None, f"# Moved: {path} -> {dest}")
    if before.link:
        raise ValueError("file became a symbolic link")
    text = before.text
    strategies: list[str] = []
    for number, hunk in enumerate(op.hunks, 1):
        text, strategy = hunk.apply(text, str(path), number)
        if strategy:
            strategies.append(strategy)
    if ending := write.line_ending(before.text):
        text = write.with_ending(text, ending)
    data = text.encode("utf-8", "surrogateescape")
    if before.data.startswith(b"\xef\xbb\xbf") and not data.startswith(b"\xef\xbb\xbf"):
        data = b"\xef\xbb\xbf" + data
    return Change(target, before, File(data), _diff(path, before.text, text), tuple(strategies))


def _plan(targets: list[Target], snapshot: Callable[[Path], File | None]) -> tuple[list[Change], list[str]]:
    overlay: dict[Path, File | None] = {}
    directories: set[Path] = set()
    changes: list[Change] = []
    errors: list[str] = []

    def read(path: Path) -> File | None:
        if path not in overlay:
            overlay[path] = snapshot(path)
        return overlay[path]

    for target in targets:
        path, destination = target.path, target.destination
        try:
            for entry in target.paths():
                if entry in directories or any(overlay.get(parent) is not None for parent in entry.parents):
                    raise ValueError("a path cannot be both a file and a directory in this patch")
            if destination is not None and read(destination) is not None:
                errors.append(f"{destination}: destination already exists — move would overwrite")
                continue
            change = _changed(target, read(path))
            if change.after is not None and (denied := write.refusal(path, change.after.text)):
                raise ValueError(denied)
            for entry in target.paths():
                directories.update(entry.parents)
            changes.append(change)
            overlay[path] = change.after
            if destination is not None:
                overlay[destination] = change.before
        except (OSError, ValueError) as problem:
            errors.append(f"{path}: {problem}")
    if not errors and not any(target.op.changes() for target in targets):
        errors.append("Patch contains no changes (only context lines were provided)")
    return changes, errors


def _publish(change: Change, ctx: ToolContext, approved: Review) -> dict[str, str] | None:
    target = change.target
    path, dest = target.path, target.destination
    current = Review()
    if (_target(target.op, ctx, current) != target or set(current.targets).difference(approved.targets)
            or _snapshot(path) != change.before):
        raise ValueError("file changed since patch validation")
    key = str(path)
    if change.after is not None:
        known = change.before is None or ledger.baseline_sha(ctx, key) == hashlib.sha256(change.before.data).hexdigest()
        content = change.after.text if change.before else change.after.data.decode("utf-8")
        source = ledger.source(path, limit=_LIMIT) if change.before else None
        if change.before and (source is None or source.data != change.before.data):
            raise ValueError("file changed since patch validation")
        written = write.write_text(path, content, ctx, source=source)
        if isinstance(written, write.Refused):
            raise ValueError(written.error)
        ledger.note_write(ctx, key, written.sha256, vouched=known)
        wrote(key, ctx)
        return written.lint
    moved_sha = None
    if dest is not None and change.before and not change.before.link:
        digest = hashlib.sha256(change.before.data).hexdigest()
        if ledger.baseline_sha(ctx, key) == digest:
            moved_sha = digest
    if dest is not None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Unlike rename on POSIX, link will not overwrite a competing writer's destination.
        os.link(path, dest, follow_symlinks=False)
    try:
        path.unlink()
    except OSError:
        if dest and os.path.samestat(path.lstat(), dest.lstat()):
            dest.unlink()
        raise
    if dest is not None:
        if moved_sha:
            ledger.note_write(ctx, str(dest), moved_sha)
        else:
            ledger.forget_served(ctx, str(dest))
        wrote(str(dest), ctx)
    ctx.state.read_stamps.pop(key, None)
    ledger.forget_served(ctx, key)
    if dest is None and change.before:
        write.record_edit(ctx, path, change.before.text, "", host=True)
    wrote(key, ctx)
    return None


def _bullets(errors: list[str]) -> str:
    return "\n".join(f"  • {message}" for message in errors)


def run(targets: list[Target], ctx: ToolContext, snapshot: Callable[[Path], File | None],
        publish: Callable[[Change], dict[str, str] | None]) -> dict[str, object]:
    changes, errors = _plan(targets, snapshot)
    if errors:
        return {"success": False, "error": "Patch validation failed (no files were modified):\n" + _bullets(errors)}
    changes_seen: list[str] = []
    moved: list[str] = []
    created: list[str] = []
    deleted: list[str] = []
    diffs: list[str] = []
    notes: list[str] = []
    lint: dict[str, object] = {}
    for change in changes:
        ctx.cancel.check()
        target = change.target
        path = str(target.path)
        try:
            if verdict := publish(change):
                lint[path] = verdict
        except (OSError, ValueError) as problem:
            errors.append(f"Failed to {target.op.kind.lower()} {path}: {problem}")
            break
        for item in target.paths():
            # The tool envelope groups move endpoints after the single-path headers.
            (moved if target.destination else changes_seen).append(str(item))
            ctx.state.extra.get("files.patch_failures", {}).pop(str(item), None)
        if target.op.kind == Kind.ADD:
            created.append(path)
        elif target.op.kind == Kind.DELETE:
            deleted.append(path)
        if change.strategies:
            notes.append(f"Non-exact match in {path} (strategy: {', '.join(change.strategies)}). "
                         "Review the diff to confirm the hunk landed where intended.")
        diffs.append(redact_file_text(change.diff, path, ctx))
    changes_seen.extend(moved)
    result: dict[str, object] = {"note": "\n".join(notes), "diff": "\n".join(diffs), "files_modified": changes_seen,
                              "files_created": created, "files_deleted": deleted, "lint": lint}
    if errors:
        result["error"] = ("Apply phase failed (state may be inconsistent — run `git diff` to assess):\n"
                           + _bullets(errors))
    elif len(changes_seen) == 1:
        result["resolved_path"] = changes_seen[0]
    return {"success": not errors, **{k: v for k, v in result.items() if v}}


def apply(body: str, ctx: ToolContext) -> str:
    try:
        ops = parse(body)
    except ValueError as problem:
        return dumps({"success": False, "error": f"Failed to parse patch: Parse error: {problem}"})
    try:
        review = Review()
        targets = _targets(ops, ctx, review)
        if denied := review.local_refusal(ctx):
            return error(denied)
    except (OSError, ValueError) as denied:
        return error(str(denied))
    paths = list(dict.fromkeys(str(path) for target in targets for path in target.paths()))
    for path in paths:
        before_write("patch", path, ctx)
    with editing(*paths):
        warnings = [warning for path in paths if (warning := ledger.stale_reason(ctx, path))]
        result = run(targets, ctx, _snapshot, lambda change: _publish(change, ctx, review))
        if warnings:
            result["_warning"] = " | ".join(warnings)
        return dumps(result)
