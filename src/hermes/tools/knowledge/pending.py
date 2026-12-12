"""Writes waiting for a profile's operator. A proposal is successful only after publication."""

import hashlib
import json
import os
import re
import stat
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Literal

from hermes.core import fs
from hermes.core.config.store import Config, ConfigStore, Unreadable
from hermes.core.json import JsonMapping
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.scalars import parse_bool
from hermes.tools.registry.types import ToolContext

type Subsystem = Literal["skills", "memory"]

_IDENTIFIER = re.compile(r"[a-f0-9]{8}")
_APPROVE_WORDS = frozenset({"on", "true", "yes", "1", "approve", "enabled"})
_NO_SLASH_PLATFORMS = frozenset({"webhook", "msgraph_webhook", "api_server", "cron"})


def enabled(config: Config, subsystem: Subsystem) -> bool:
    value = config.get((subsystem, "write_approval"))
    return value if isinstance(value, bool) else isinstance(value, str) and value.strip().lower() in _APPROVE_WORDS


def requires_review(ctx: ToolContext, subsystem: Subsystem) -> bool:
    """A toggle applies to the next call in an already open chat. An unreadable policy cannot grant a write."""
    ctx.check_profile()
    try:
        current = ConfigStore(ctx.home.path).load(lookup=ctx.environ.get)
    except (OSError, ValueError, Unreadable):
        return True
    if current.get((subsystem, "write_approval")) is None:
        return enabled(ctx.config, subsystem)
    return enabled(current, subsystem)


def folder(owner: ProfileOwner, subsystem: Subsystem, *, create: bool = False) -> Path:
    owner.check()
    path = owner.path
    for part in ("pending", subsystem):
        path /= part
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode) or path.is_junction():
            raise ValueError("Expected a private pending directory.")
    return path


def stage(ctx: ToolContext, subsystem: Subsystem, payload: Mapping[str, object], summary: str) -> str:
    """Choose a new short ID without replacing an earlier unreviewed proposal."""
    owner = ctx.state.profile_owner or ProfileOwner.bind(ctx.home.path)
    path = folder(owner, subsystem, create=True)
    identity = path.lstat()

    def check(key: str) -> None:
        if not os.path.samestat(identity, folder(owner, subsystem).lstat()):
            raise ValueError("The pending folder changed.")
        # A reviewer moves .json to .applying and may need to put it back on refusal.
        if os.path.lexists(path / f"{key}.json") or os.path.lexists(path / f"{key}.applying"):
            raise FileExistsError("This proposal ID is in use.")

    origin = "background_review" if ctx.state.reviewed_skills is not None else "foreground"
    for _ in range(8):
        key = uuid.uuid4().hex[:8]
        record = {"id": key, "subsystem": subsystem, "action": payload.get("action", ""), "summary": summary.strip(),
                  "origin": origin, "created_at": time.time(), "payload": dict(payload)}
        try:
            fs.atomic_write(path / f"{key}.json", json.dumps(record, indent=2, ensure_ascii=False), mode=0o600,
                            create_only=True, before_replace=partial(check, key))
        except FileExistsError:
            continue
        return key
    raise FileExistsError("No free pending ID.")


def staged_message(ctx: ToolContext, subsystem: Subsystem) -> str:
    """Headless runs name the folder because nobody can type slash commands there."""
    headless = bool((ctx.environ.get("HERMES_KANBAN_TASK") or "").strip()) or parse_bool(
        ctx.environ.get("HERMES_CRON_SESSION"), False) or ctx.platform in _NO_SLASH_PLATFORMS
    command = f"/{subsystem} pending"
    where = (f"pending records live in {ctx.home.path / 'pending' / subsystem} "
             f"(review from an interactive CLI session with {command})") if headless else f"review with {command}"
    return f"Staged for approval ({subsystem}.write_approval is on). Not yet saved — {where}."


@dataclass(frozen=True, slots=True)
class Proposal:
    key: str
    summary: str
    background: bool
    created_at: float
    payload: JsonMapping
    revision: str


def _read(path: Path, subsystem: Subsystem, key: str) -> Proposal | None:
    try:
        folder_info, info = path.parent.lstat(), path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None
        row = fs.read_json(path, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not isinstance(row, dict) or row.get("id") != key or row.get("subsystem") != subsystem:
        return None
    payload, created, summary = row.get("payload"), row.get("created_at"), row.get("summary")
    if not isinstance(payload, dict) or not isinstance(created, (int, float)) or not isinstance(summary, str):
        return None
    # Compare the original file in its original directory, including JSON type differences
    # (True == 1 in Python). A rename into the claimed state changes ctime, not these fields.
    version = (folder_info.st_dev, folder_info.st_ino, info.st_dev, info.st_ino, info.st_mtime_ns, row)
    revision = hashlib.sha256(json.dumps(version).encode()).hexdigest()
    return Proposal(key, summary, row.get("origin") == "background_review", created, payload, revision)


def proposals(owner: ProfileOwner, subsystem: Subsystem) -> list[Proposal]:
    path = folder(owner, subsystem)
    rows = [_read(file, subsystem, file.stem) for file in path.glob("*.json") if _IDENTIFIER.fullmatch(file.stem)]
    owner.check()
    return sorted((row for row in rows if row is not None), key=lambda row: (row.created_at, row.key))


def interrupted(owner: ProfileOwner, subsystem: Subsystem) -> list[str]:
    """Claims have unknown outcomes. Show their names without replaying or deleting them."""
    base = folder(owner, subsystem)
    return sorted(file.name for file in base.glob("*.applying") if _IDENTIFIER.fullmatch(file.stem))


def decide(owner: ProfileOwner, subsystem: Subsystem, proposal: Proposal, apply: Callable[[], bool]) -> None:
    """Claim one reviewed file. Never repeat an interrupted write automatically.

    A normal refusal restores the proposal. A crash leaves an explicit .applying file for
    manual inspection because the operation may already have changed user data.
    """
    if not _IDENTIFIER.fullmatch(proposal.key):
        raise ValueError("Invalid proposal ID.")
    base = folder(owner, subsystem)
    current = base / f"{proposal.key}.json"
    claimed = current.with_suffix(".applying")

    def check(path: Path) -> None:
        folder(owner, subsystem)
        if _read(path, subsystem, proposal.key) != proposal:
            raise ValueError("The proposal changed. Check the pending folder before trying again.")

    check(current)
    fs.rename_exclusive(current, claimed)
    fs.fsync_dir(base)
    check(claimed)
    applied = apply()
    check(claimed)
    if applied:
        claimed.unlink()
    else:
        fs.rename_exclusive(claimed, current)
    fs.fsync_dir(base)
