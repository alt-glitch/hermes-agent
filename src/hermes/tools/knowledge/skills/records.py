"""What skill_manage leaves beside the skills it changes, in the formats other readers already use:

- `.usage.json` provenance and counters (the curator and `hermes curator` read them), and the pin
  and lock flags the delete and write guards read;
- the audit ledger `skills/.curator_ledger.jsonl` with content-addressed blobs under
  `.curator_backups/blobs/` (`hermes curator` lists and rolls back from it);
- staged writes under `pending/skills/<id>.json` when `skills.write_approval` is on (`/skills pending`).
"""

import hashlib
import json
import logging
import os
import re
import stat
import time
import uuid
from collections.abc import Mapping
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hermes.core.fs import FileLock, atomic_write, fsync_dir
from hermes.core.scalars import parse_bool
from hermes.tools.knowledge.skills import usage as usage
from hermes.tools.knowledge.skills.hub_sources import contained

logger = logging.getLogger(__name__)

_TRANSIENT = frozenset({".venv", "venv", "env", ".env", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache",
                        ".ruff_cache", ".git"})
_APPROVE_WORDS = frozenset({"on", "true", "yes", "1", "approve", "enabled"})
_NO_SLASH_PLATFORMS = frozenset({"webhook", "msgraph_webhook", "api_server", "cron"})


# --- .usage.json ---------------------------------------------------------------------------------


def _read_usage(skills_dir: Path) -> dict[str, Any]:
    """The sidecar strictly: a damaged file raises (a lock must never read as "unlocked")."""
    path = skills_dir / ".usage.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} holds a JSON {type(data).__name__}, not an object")
    return data


def flag(skills_dir: Path, name: str, key: str) -> bool:
    """`pinned` / `locked` of *name*. Raises on an unreadable sidecar."""
    record = _read_usage(skills_dir).get(name)
    return bool(record.get(key)) if isinstance(record, dict) else False


def _mutate(skills_dir: Path, name: str, change: Any) -> None:
    def apply(data: dict[str, Any]) -> None:
        record = data.get(name)
        if not isinstance(record, dict):
            record = data[name] = usage._empty_record()
        change(record, data)
    try:
        usage._update(skills_dir, apply)
    except (OSError, ValueError) as e:
        logger.debug("skill usage update for %s failed: %s", name, e)


def record_created(skills_dir: Path, name: str, *, agent_created: bool = False) -> None:
    """A foreground create is a new logical skill taught by the user: `created_by: "learn"`, never the
    curator's `"agent"` opt-in."""
    def reset(record: dict[str, Any], _data: dict[str, Any]) -> None:
        record.clear()
        record.update(usage._empty_record(), created_by="agent" if agent_created else "learn")
    _mutate(skills_dir, name, reset)


def record_installed(skills_dir: Path, name: str) -> None:
    def installed(record: dict[str, Any], _data: dict[str, Any]) -> None:
        record.update(created_by="installed", state="active", archived_at=None)
    _mutate(skills_dir, name, installed)


def record_patch(skills_dir: Path, name: str) -> None:
    def bump(record: dict[str, Any], _data: dict[str, Any]) -> None:
        record["patch_count"] = usage._count(record.get("patch_count")) + 1
        record["last_patched_at"] = usage._now()
        record["patch_generation"] = usage._count(record.get("patch_generation")) + 1
    _mutate(skills_dir, name, bump)


def forget(skills_dir: Path, name: str) -> None:
    try:
        usage._update(skills_dir, lambda data: data.pop(name, None))
    except (OSError, ValueError) as e:
        logger.debug("skill usage forget for %s failed: %s", name, e)


# --- the audit ledger ----------------------------------------------------------------------------


def ledger_on(config: Any) -> bool:
    skills = config.get("skills")
    return parse_bool(skills.get("ledger", True), True) if isinstance(skills, dict) else True


def snapshot(home: Path, root: Path | None) -> list[dict[str, str]]:
    """`{path, sha256}` of every file under *root* (transient trees left out), each stored as a blob."""
    if root is None or not root.is_dir():
        return []
    files = sorted(p for p in root.rglob("*") if p.is_file()
                   and not any(part in _TRANSIENT for part in p.relative_to(root).parts[:-1]))
    return [{"path": str(f), "sha256": store_blob(home, f.read_bytes())} for f in files]


def store_blob(home: Path, data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()
    dest = contained(home, f".curator_backups/blobs/{digest}")
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not dest.exists():
        with suppress(FileExistsError):  # another capture may have stored the same digest
            atomic_write(dest, data, mode=0o600, create_only=True)
    return digest


def ledger_lock(home: Path) -> FileLock:
    lock = contained(home, "skills/.locks/ledger.lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    return FileLock(lock)


def append_ledger(home: Path, action: str, skill: str, before: list[dict[str, str]], after: list[dict[str, str]],
                  evidence: Mapping[str, Any], *, actor: str = "agent", durable: bool = False) -> str | None:
    """Keep only changed files, except when capturing a complete safety row for explicit undo."""
    previous = {item["path"]: item["sha256"] for item in before}
    same = set() if action == "pre-rollback" else {
        item["path"] for item in after if previous.get(item["path"]) == item["sha256"]}
    key = uuid.uuid4().hex[:12]
    row = {"id": key, "ts": datetime.now(UTC).isoformat(), "actor": actor, "action": action,
           "skill": skill, "evidence": dict(evidence), "before": [i for i in before if i["path"] not in same],
           "after": [i for i in after if i["path"] not in same]}
    try:
        with ledger_lock(home):
            path = contained(home, "skills/.curator_ledger.jsonl")
            flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags, 0o600), "a+b") as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Expected a regular skill ledger.")
                if info.st_size:
                    # A prior interrupted append must not swallow the next undo record.
                    file.seek(-1, os.SEEK_END)
                    if file.read(1) != b"\n":
                        file.write(b"\n")
                file.write((json.dumps(row, ensure_ascii=False) + "\n").encode())
                if durable:
                    file.flush()
                    os.fsync(file.fileno())
            if durable:
                fsync_dir(path.parent)
        return key
    except (OSError, ValueError) as error:
        if durable:
            raise
        logger.warning("skill ledger append failed (%s); the mutation stands", error)
        return None


# --- skills.write_approval -----------------------------------------------------------------------


def approval_on(config: Any) -> bool:
    skills = config.get("skills")
    value = skills.get("write_approval") if isinstance(skills, dict) else None
    return value if isinstance(value, bool) else isinstance(value, str) and value.strip().lower() in _APPROVE_WORDS


def staged_message(home: Path, platform: str, environ: Mapping[str, str]) -> str:
    """Name `/skills pending` only where someone can type it; headless runs get the directory."""
    headless = bool((environ.get("HERMES_KANBAN_TASK") or "").strip()) or parse_bool(
        environ.get("HERMES_CRON_SESSION"), False) or platform in _NO_SLASH_PLATFORMS
    where = (f"pending records live in {home / 'pending' / 'skills'} (review from an interactive CLI session with "
             "/skills pending)") if headless else "review with /skills pending"
    return f"Staged for approval (skills.write_approval is on). Not yet saved — {where}."


def stage(home: Path, payload: Mapping[str, Any], gist: str) -> str:
    """Write the pending record; its id. A failed write loses the staged change, never commits it."""
    pending_id = uuid.uuid4().hex[:8]
    record = {"id": pending_id, "subsystem": "skills", "action": payload.get("action", ""), "summary": gist.strip(),
              "origin": "foreground", "created_at": time.time(), "payload": dict(payload)}
    path = home / "pending" / "skills" / f"{pending_id}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(record, indent=2, ensure_ascii=False))
    except OSError as e:
        logger.error("Failed to stage pending skills write: %s", e)
    return pending_id


def gist(action: str, name: str, args: Mapping[str, Any]) -> str:
    """One line for the review list: create/rewrite quote the description, patch counts lines."""
    content = str(args.get("content") or "")
    if action in ("create", "edit") and content:
        found = re.search(r"^description:\s*(.+)$", content, re.MULTILINE)
        desc = found.group(1).strip().strip("'\"")[:140] if found else ""
        size = f"{len(content) // 1024 + 1} KB" if len(content) >= 1024 else f"{len(content)} chars"
        return f"{'create' if action == 'create' else 'rewrite'} '{name}'{f' — {desc}' if desc else ''} ({size})"
    if action == "patch":
        old, new = str(args.get("old_string") or ""), str(args.get("new_string") or "")
        added, removed = (new.count("\n") + 1 if new else 0), (old.count("\n") + 1 if old else 0)
        return f"patch '{name}' {args.get('file_path') or 'SKILL.md'} (+{added}/-{removed} lines)"
    path = args.get("file_path") or ""
    return {"write_file": f"write {path} in '{name}'", "remove_file": f"remove {path} from '{name}'",
            "delete": f"delete skill '{name}'"}.get(action, f"{action} '{name}'")
