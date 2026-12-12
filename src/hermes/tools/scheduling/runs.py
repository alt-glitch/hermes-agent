"""Read-only scheduling facts shared by the owner, CLI and Desktop history."""

import heapq
import os
import stat
from datetime import datetime, tzinfo
from pathlib import Path

from hermes.core import clock, proc
from hermes.core.clock import wall_instant
from hermes.core.json import JsonObject
from hermes.store.cron import Owner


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


def job_zone(raw: JsonObject, profile_zone: tzinfo) -> tzinfo:
    """The job's pinned zone, else the profile's (an unknown pin is a problem `decode` reports)."""
    pinned = raw.get("timezone")
    if isinstance(pinned, str) and pinned.strip():
        try:
            return clock.named_zone(pinned)
        except clock.UnknownZone:
            return profile_zone
    return profile_zone


def host_liveness(owner: Owner) -> proc.Verdict:
    """Same host: the pid with the recorded start time is this owner; any other process is not."""
    if owner.started is None or owner.pid <= 0:
        return proc.Verdict.UNKNOWN
    live = proc.ProcessId.read(owner.pid)
    if live is None:
        return proc.Verdict.OTHER
    return proc.Verdict.SAME if live.start_ticks == owner.started else proc.Verdict.OTHER
