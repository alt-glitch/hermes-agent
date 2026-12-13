"""Per-skill usage counters in ``skills/.usage.json`` (the skills curator reads it too: its stale
timer keys off ``last_used_at``), and the per-conversation repeat-view stub of skill_view.
"""

import copy
import hashlib
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hermes.core.fs import FileLock, atomic_write
from hermes.core.profiles.ownership import marker
from hermes.tools.registry.types import ConversationState, ToolContext

logger = logging.getLogger(__name__)

_DEDUP_KEY = "skill_view_seen"
_DEDUP_CAP = 200
_DEDUP_MESSAGE = (
    "Skill content unchanged since it was loaded earlier in this "
    "conversation — refer to the earlier skill_view result; it is still "
    "current and complete. (Re-issued after context compression, this "
    "returns the full content again.)")


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _empty_record() -> dict[str, Any]:
    return {"created_by": None, "use_count": 0, "view_count": 0, "last_used_at": None, "last_viewed_at": None,
            "patch_count": 0, "patch_generation": 0, "last_reused_patch_generation": 0, "last_patched_at": None,
            "created_at": _now(), "state": "active", "pinned": False, "archived_at": None, "first_seen_at": None}


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _update(skills_dir: Path, change: Callable[[dict[str, Any]], None]) -> None:
    """Read-modify-write under the lock every writer of the sidecar takes; rewritten only when
    changed, and never over a sidecar that does not parse (that would erase the curator's pins)."""
    path = skills_dir / ".usage.json"
    with FileLock(str(path) + ".lock"):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            data = {}
        if not isinstance(data, dict):
            raise ValueError(f"{path} does not hold an object")
        before = copy.deepcopy(data)
        change(data)
        if data != before:
            atomic_write(path, json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False))


def record_view(ctx: ToolContext, name: str) -> None:
    """A successful skill_view is a view and a use (loading a skill is acting on it)."""
    def available() -> bool:
        ctx.check_profile()
        return ctx.state.profile_owner is not None or marker(ctx.home) is None

    def bump(data: dict[str, Any]) -> None:
        if not available():
            return
        rec = data.get(name)
        if not isinstance(rec, dict):
            rec = data[name] = _empty_record()
        rec["view_count"] = _count(rec.get("view_count")) + 1
        rec["last_viewed_at"] = _now()
        uses, gen = _count(rec.get("use_count")), _count(rec.get("patch_generation"))
        last = min(_count(rec.get("last_reused_patch_generation")), gen)
        rec.update(use_count=uses + 1, last_used_at=_now(), patch_generation=gen,
                   last_reused_patch_generation=gen if uses > 0 and gen > last else last)
    try:
        if available():
            _update(ctx.home.path / "skills", bump)
    except (OSError, ValueError) as e:
        logger.debug("skill usage update for %s failed: %s", name, e)


def repeat_view_stub(state: ConversationState, name: str, file_path: str | None, payload: dict[str, Any],
                     result: str) -> str | None:
    """A short stub when this conversation was already served exactly *result* for this skill file;
    else remember it and return None. Setup-needed views always repeat: readiness changes without
    the file changing."""
    if payload.get("setup_needed") or payload.get("readiness_status") == "setup_needed":
        return None
    seen: dict[tuple[str, str], str] = state.extra.setdefault(_DEDUP_KEY, {})
    resolved = str(payload.get("name") or name)
    key, digest = (resolved, file_path or ""), hashlib.sha256(result.encode("utf-8")).hexdigest()
    if seen.get(key) == digest:
        return json.dumps({
            "success": True, "status": "unchanged", "name": resolved, "file": file_path or "SKILL.md",
            "dedup": True, "content_returned": False, "message": _DEDUP_MESSAGE}, ensure_ascii=False)
    seen.pop(key, None)  # re-insert at the end: eviction drops the least recently served
    seen[key] = digest
    while len(seen) > _DEDUP_CAP:
        del seen[next(iter(seen))]
    return None


def forget_views(state: ConversationState) -> None:
    """Compression replaces earlier results with markers, so a later view must return the content."""
    state.extra.pop(_DEDUP_KEY, None)
