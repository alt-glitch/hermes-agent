"""Writes waiting for a profile's operator. A proposal is successful only after publication."""

import json
import os
import stat
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from hermes.core import fs
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.scalars import parse_bool
from hermes.tools.registry.types import ToolContext

type Subsystem = Literal["skills", "memory"]

_NO_SLASH_PLATFORMS = frozenset({"webhook", "msgraph_webhook", "api_server", "cron"})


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

    def check() -> None:
        if not os.path.samestat(identity, folder(owner, subsystem).lstat()):
            raise ValueError("The pending folder changed.")

    origin = "background_review" if ctx.state.reviewed_skills is not None else "foreground"
    for _ in range(8):
        key = uuid.uuid4().hex[:8]
        record = {"id": key, "subsystem": subsystem, "action": payload.get("action", ""), "summary": summary.strip(),
                  "origin": origin, "created_at": time.time(), "payload": dict(payload)}
        try:
            fs.atomic_write(path / f"{key}.json", json.dumps(record, indent=2, ensure_ascii=False), mode=0o600,
                            create_only=True, before_replace=check)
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
