"""What this conversation has seen of each file: the read-before-write ledger and the read dedup.

State lives in `ctx.state`: `read_stamps[resolved path] -> Seen`, and `extra["files.dedup"]`. A
whole-file overwrite needs a *baseline*: the exact bytes on disk (stat fields plus sha256) that the
conversation read in full, paged through to the last line, wrote itself, or patched from a baseline."""

import hashlib
import os
import stat
from dataclasses import dataclass, field, replace

from hermes.tools.registry.types import ToolContext

# (st_dev, st_ino, size, mtime_ns, ctime_ns) and the same plus the sha256 digest.
Meta = tuple[int, int, int, int, int]
Version = tuple[int, int, int, int, int, bytes]
_COVERAGE_CAP = 256


@dataclass(frozen=True, slots=True)
class Seen:
    read_mtime: int | None = None        # mtime at the last read or own write (None: never stamped)
    partial: bool = False                # that read was not a whole-file view
    baseline: Version | None = None      # whole content known at this version
    blind_sha: str | None = None         # own patch landed these bytes without a baseline
    coverage: tuple[Version, tuple[tuple[int, int], ...], bool] | None = None  # pages read at one version


@dataclass(slots=True)
class Dedup:
    """Regions already served unchanged, keyed (path, offset, limit) -> file metadata at serve time."""
    served: dict[tuple[str, int, int], Meta] = field(default_factory=dict)
    hits: dict[tuple[str, int, int], int] = field(default_factory=dict)


def meta(path: str) -> Meta | None:
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def version(path: str) -> Version | None:
    """A byte snapshot, not only mtime (editors and copy tools can preserve it); None when the file
    is not regular or changed while it was hashed."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                return None
            digest = hashlib.file_digest(stream, "sha256").digest()
    except (OSError, ValueError):
        return None
    fields = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
    return (*fields, digest) if meta(path) == fields else None


def _get(ctx: ToolContext, path: str) -> Seen:
    return ctx.state.read_stamps.get(path) or Seen()


def dedup(ctx: ToolContext) -> Dedup:
    return ctx.state.extra.setdefault("files.dedup", Dedup())


def stale_reason(ctx: ToolContext, path: str) -> str | None:
    """Why an edit of *path* would be based on an outdated or partial view, else None."""
    seen = ctx.state.read_stamps.get(path)
    current = meta(path)
    if seen is None or seen.read_mtime is None or current is None:
        return None
    if current[3] != seen.read_mtime:
        return (f"{path} was modified since you last read it on disk (external edit or unrecorded writer). "
                "Re-read the file before writing.")
    if seen.partial:
        return (f"{path} was last read with offset/limit pagination (partial view). Read the remaining pages, "
                "or use patch, before overwriting it.")
    return None


def overwrite_blocker(ctx: ToolContext, path: str) -> str | None:
    """Why write_file must not replace *path*, else None: net-new files and files whose current
    bytes are a baseline may be replaced."""
    if stale := stale_reason(ctx, path):
        return stale
    if not os.path.exists(path):
        return None
    seen, current = _get(ctx, path), version(path)
    if seen.baseline is not None and current == seen.baseline:
        return None
    if seen.blind_sha is not None and current is not None and current[-1].hex() == seen.blind_sha:
        return ("Your patch changed this file without a full view of its current content. Read the current file "
                "in full before a whole-file overwrite, or continue with targeted patches.")
    return (f"{path} exists but this task has not seen its full current content (never read, patched without a "
            "prior full read, or only a redacted/partial view). Read the file — every page of it, if it needs "
            "offset/limit — or use patch for a targeted edit; a stale conversation copy must not overwrite the "
            "current disk content.")


def _covered(seen: Seen, current: Version, start: int, end: int, total: int, redacted: bool) -> tuple[Seen, bool]:
    """Merge one page into the coverage taken at *current*; complete when pages reach 1..total unredacted."""
    entry = seen.coverage
    if entry is None or entry[0] != current or len(entry[1]) > _COVERAGE_CAP:
        entry = (current, (), False)
    merged: list[tuple[int, int]] = []
    for s, e in sorted((*entry[1], (start, end))):
        if merged and s <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    redacted = entry[2] or redacted
    complete = total > 0 and merged[0][0] <= 1 and merged[0][1] >= total and not redacted
    return replace(seen, coverage=(current, tuple(merged), redacted)), complete


def note_read(ctx: ToolContext, path: str, before: Meta | None, *, limit: int, partial: bool, redacted: bool,
              start: int, end: int, total: int, served: bool = True, remote: Version | None = None) -> None:
    """A page was served. Only a read whose file did not change under it may vouch for its bytes.
    A page a script read (*served* False) was never shown to the model: it earns no dedup stub."""
    current = remote if remote is not None else version(path) if before is not None else None
    stable = current is not None and current[:-1] == before
    seen, complete = _get(ctx, path), False
    if stable and current is not None:
        complete = seen.baseline == current
        if not complete and not partial:
            complete = not redacted
        elif not complete:
            seen, complete = _covered(seen, current, start, end, total, redacted)
    seen = replace(seen, baseline=current, blind_sha=None) if complete else replace(seen, baseline=None)
    mtime = current[3] if current is not None else (m[3] if (m := meta(path)) else None)
    ctx.state.read_stamps[path] = replace(seen, read_mtime=mtime, partial=not complete)
    if not served:
        return
    table, key = dedup(ctx), (path, start, limit)
    table.hits.pop(key, None)
    if stable and before is not None:
        table.served[key] = before
    else:
        table.served.pop(key, None)


def note_write(ctx: ToolContext, path: str, written_sha: str | None, *, vouched: bool = True) -> None:
    """Own write landed *written_sha*: a baseline when the conversation knew every byte, else a blind patch."""
    current = version(path)
    seen = _get(ctx, path)
    landed = current is not None and written_sha is not None and current[-1].hex() == written_sha
    if landed and vouched:
        seen = replace(seen, baseline=current, blind_sha=None)
    elif written_sha is not None and not vouched:
        seen = replace(seen, baseline=None, blind_sha=written_sha)
    ctx.state.read_stamps[path] = replace(seen, read_mtime=current[3] if current else None, partial=False)
    forget_served(ctx, path)


def baseline_sha(ctx: ToolContext, path: str) -> str | None:
    """The sha256 of *path* when its bytes on disk are still this conversation's baseline."""
    seen = _get(ctx, path)
    current = version(path)
    return current[-1].hex() if seen.baseline is not None and current == seen.baseline else None


def forget_served(ctx: ToolContext, path: str) -> None:
    table = dedup(ctx)
    for key in [k for k in table.served if k[0] == path]:
        del table.served[key]
        table.hits.pop(key, None)
