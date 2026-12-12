"""Reading a job's run documents back: what `context_from` hands the next run.

A job may list other jobs (or `self`) in `context_from`; each run then sees the latest usable answer
of each, ahead of its prompt (`main` 5ac5365923, `self` 47d7661aa8). "Usable", as `main` reads its
documents (`cron/scheduler_prompt.py:94-204`):

- newest document first (by modification time); a blank one, or a silent audit (a header saying
  `**Status:** no_change`, `**Status:** silent`, or the wake gate's line), is passed over;
- an agent document carries length frames (`**Prompt Characters:** N`, `**Response Characters:** M`):
  the answer is exactly those M characters, and a document whose frames do not add up (a truncated
  write) is passed over; a document with no `## Response` (a script job, a failure) is used whole;
  an older unframed one gives what follows its last `## Response`;
- an answer that is blank or a silence marker is passed over for an older one;
- each source is clipped to 8000 characters, head and tail.

For `self`, the intro also says when the previous message never reached the user, from the
execution ledger's delivery outcome of the job's latest message-bearing run (c684a9730e).
"""

import heapq
import logging
import os
import re
import stat
from collections.abc import Callable
from datetime import datetime, tzinfo
from pathlib import Path

from hermes.core.clock import wall_instant
from hermes.core.ids import JobId
from hermes.cron.deliver import silent
from hermes.cron.prompt import SELF_HEADING, SELF_INTRO, UPSTREAM_INTRO, Block
from hermes.cron.record import Job

log = logging.getLogger("hermes.cron")

MAX_CHARS = 8000
_PROMPT_FRAME = re.compile(r"(?m)^\*\*Prompt Characters:\*\* (\d+)\n## Prompt\n\n")
_RESPONSE_FRAME = re.compile(r"(?m)^\*\*Response Characters:\*\* (\d+)\n## Response\n\n")
_SILENT_AUDIT = ("**Status:** no_change", "**Status:** silent", "Script gate returned `wakeAgent=false`")
_HEX = frozenset("0123456789abcdef")
UNDELIVERED = {
    "failed": ("That output was NOT delivered: the platform refused it{reason}. The user has not seen it, so do not "
               "treat it as already reported."),
    "not_configured": ("That output was not delivered anywhere (the job had no delivery target). The user has not "
                       "seen it."),
    "queued": "Delivery of that output was never confirmed; the user may not have seen it.",
}

type LastOutcome = Callable[[JobId], str | None]
"""A job id -> the delivery outcome of its latest run that had a message (None: none, or silent)."""


def answer(document: str) -> str | None:
    """The reusable answer of one run document, or None when it has none."""
    frame = _PROMPT_FRAME.search(document)
    if frame is not None and document.find("## Prompt\n\n") == frame.end() - len("## Prompt\n\n"):
        start = frame.end() + int(frame.group(1)) + 2
        response = _RESPONSE_FRAME.match(document, start)
        tail = document[response.end():] if response is not None else ""
        if response is None or len(tail) != int(response.group(1)) + 1 or not tail.endswith("\n"):
            return None
        text = tail[:-1].strip()
    elif "## Response" not in document:
        return document.strip()
    else:
        text = document.rpartition("## Response")[2].strip()
    return None if not text or silent(text) else text


def _audit(document: str) -> bool:
    head = document.split("\n---\n", 1)[0].split("\n## Prompt", 1)[0]
    return document.startswith("# Cron Job:") and any(line.startswith(_SILENT_AUDIT) for line in head.splitlines())


def recent_documents(folder: Path, zone: tzinfo, limit: int) -> list[tuple[float, str]]:
    """Read bounded previews of the job's newest retained outputs in their writer's zone."""
    if any(path.is_symlink() for path in (folder, folder.parent, folder.parent.parent)):
        return []
    names = (file for file in folder.glob("????-??-??_??-??-??.md") if not file.is_symlink())
    documents = []
    for file in heapq.nlargest(limit, names):
        try:
            when = wall_instant(datetime.strptime(file.stem, "%Y-%m-%d_%H-%M-%S"), zone)
            if not stat.S_ISREG(file.lstat().st_mode):
                continue
            fd = os.open(file, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(fd, "rb") as stream:
                text = stream.read(4096).decode("utf-8-sig", errors="replace")
        except (OSError, ValueError, OverflowError):
            continue
        content = text.partition("\n---\n")[2] or text
        preview = " ".join(content.split())
        documents.append((when.epoch, preview[:179].rstrip() + "…" if len(preview) > 180 else preview))
    return documents


def latest(folder: Path) -> str | None:
    """The newest usable answer among a job's documents."""
    try:
        files = sorted(folder.glob("*.md"), key=lambda f: f.stat().st_mtime, reverse=True)
    except OSError as error:
        log.warning("context_from: failed to read output for job %r: %s", folder.name, error)
        return None
    for file in files:
        try:
            document = file.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:
            log.warning("context_from: failed to read output for job %r: %s", folder.name, error)
            continue
        if not document.strip() or _audit(document):
            continue
        if (found := answer(document)) is not None:
            return found
    return None


def clip(text: str) -> str:
    if len(text) <= MAX_CHARS:
        return text
    keep = MAX_CHARS // 2
    return f"{text[:keep]}\n\n[... {len(text) - 2 * keep} chars omitted ...]\n\n{text[-keep:]}"


def _undelivered(job: Job, last: LastOutcome | None) -> str:
    try:
        outcome = last(job.id) if last is not None else None
    except Exception:   # an unreadable ledger only costs the note
        log.debug("cron job %s: ledger unreadable for the continuity note", job.id, exc_info=True)
        return ""
    note = UNDELIVERED.get(outcome or "")
    if note is None:
        return ""
    error = " ".join((job.last_delivery_error or "").split())[:160]
    return note.format(reason=f" ({error})" if error else "")


def blocks(job: Job, output_root: Path, last: LastOutcome | None = None) -> tuple[Block, ...]:
    """One block per source that has a usable answer, in the job's `context_from` order."""
    found: list[Block] = []
    for ref in job.context_from:
        source = job.id if ref.strip().lower() == "self" else ref
        if not source or not set(source) <= _HEX:   # ids are hex; anything else could leave output/
            log.warning("context_from: skipping invalid job_id %r for job_id=%r name=%r", source, job.id, job.name)
            continue
        text = latest(output_root / source)
        if text is None:
            continue
        if source == job.id:
            intro = f"{SELF_INTRO} {_undelivered(job, last)}".rstrip()
            found.append(Block(SELF_HEADING, intro, clip(text)))
        else:
            found.append(Block(f"Output from job '{source}'", UPSTREAM_INTRO, clip(text)))
    return tuple(found)
