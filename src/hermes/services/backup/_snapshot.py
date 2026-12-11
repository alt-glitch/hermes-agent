"""Quick snapshots (`hermes backup -q`): the few files a profile cannot be rebuilt without, copied to
`<home>/state-snapshots/<id>/` with a `manifest.json`, the layout `main` writes and reads back.

A snapshot is staged under a hidden name and renamed into place, so a listed snapshot is whole.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from hermes.core import fs
from hermes.services.backup import _sqlite

FOLDER = "state-snapshots"
KEEP = 20
# Files or folders, relative to the profile home; missing ones are skipped.
STATE_FILES = (
    "state.db",
    "config.yaml",
    ".env",
    "auth.json",
    "cron/jobs.json",
    "cron/executions.db",
    "gateway_state.json",
    "channel_directory.json",
    "channel_aliases.json",
    "processes.json",
    "gateway/discord_message_recovery.db",
    "projects.db",
    "response_store.db",
    "memory_store.db",
    "verification_evidence.db",
    "kanban.db",
    "kanban/boards",
    "pairing",
    "platforms/pairing",
    "feishu_comment_pairing.json",
)
_HEAVY = ("workspaces", "attachments")  # a board's scratch folders: rebuilt, and large


@dataclass(frozen=True, slots=True)
class Snapshot:
    id: str
    folder: Path
    files: int
    failed: tuple[str, ...]


def _sources(home: Path) -> list[tuple[Path, str]]:
    out = []
    for rel in STATE_FILES:
        src = home / rel
        if src.is_dir():
            for sub in sorted(src.rglob("*")):
                sub_rel = sub.relative_to(home).as_posix()
                if sub.is_file() and not any(f"/{h}/" in f"/{sub_rel}/" for h in _HEAVY):
                    out.append((sub, sub_rel))
        elif src.is_file():
            out.append((src, rel))
    return out


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix == ".db" and src.stat().st_size and _sqlite.is_database(src):
        _sqlite.snapshot(src, dst)
    else:
        shutil.copy2(src, dst)


def take(
    home: Path,
    label: str | None = None,
    *,
    keep: int = KEEP,
    now: datetime | None = None,
    max_file_size: int | None = None,
    prune_label_only: bool = False,
) -> Snapshot | None:
    """Snapshot *home*'s state files; None when there is nothing to copy. A database that cannot be
    copied consistently is named in `failed`, and then older snapshots are not pruned: one of them
    may hold the only good copy. *max_file_size*: a larger file is skipped and named in the manifest's
    `oversized_skipped` (the pre-update snapshot's 1 GiB: a 24 GB state.db must not stall an update).
    *prune_label_only*: prune only snapshots carrying *label* (the user's own are never removed)."""
    root = home / FOLDER
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}-{label}" if label else stamp
    snap_id, n = base, 2
    while (root / snap_id).exists():
        snap_id, n = f"{base}-{n}", n + 1
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(root, 0o700)
    staging = root / f".{snap_id}.{os.getpid()}.partial"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(mode=0o700)
    sizes: dict[str, int] = {}
    failed: list[str] = []
    oversized: list[str] = []
    try:
        for src, rel in _sources(home):
            try:
                if max_file_size is not None and src.stat().st_size > max_file_size:
                    oversized.append(rel)
                    continue
                _copy(src, staging / rel)
                sizes[rel] = (staging / rel).stat().st_size
            except _sqlite.CopyFailed:
                failed.append(rel)
            except OSError:
                continue
        if not sizes:
            return None
        meta = {
            "id": snap_id,
            "timestamp": stamp,
            "label": label,
            "file_count": len(sizes),
            "total_size": sum(sizes.values()),
            "files": sizes,
            "failed_dbs": failed,
            "oversized_skipped": oversized,
        }
        (staging / "manifest.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        _private(staging)
        os.replace(staging, root / snap_id)
        fs.fsync_dir(root)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    if not failed:
        prune(root, keep, suffix=f"-{label}" if prune_label_only and label else "")
    return Snapshot(snap_id, root / snap_id, len(sizes), tuple(failed))


def _labelled(name: str, suffix: str) -> bool:
    """`<stamp>-<label>` or `<stamp>-<label>-<n>` (a second one in the same second)."""
    return not suffix or name.endswith(suffix) or suffix + "-" in name


def _private(tree: Path) -> None:
    """Owner-only and on disk before it becomes visible: a snapshot is trusted once listed."""
    for dirpath, _dirs, names in os.walk(tree):
        os.chmod(dirpath, 0o700)
        for name in names:
            path = os.path.join(dirpath, name)
            os.chmod(path, 0o600)
            fd = os.open(path, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        fs.fsync_dir(Path(dirpath))


def listed(home: Path) -> list[str]:
    root = home / FOLDER
    try:
        return sorted(
            (
                d.name
                for d in root.iterdir()
                if d.is_dir() and not d.name.startswith(".") and (d / "manifest.json").exists()
            ),
            reverse=True,
        )
    except OSError:
        return []


def prune(root: Path, keep: int, *, suffix: str = "") -> int:
    folders = sorted(
        (
            d
            for d in root.iterdir()
            if d.is_dir()
            and not d.name.startswith(".")
            and not d.name.endswith(".partial")
            and _labelled(d.name, suffix)
        ),
        key=lambda d: d.name,
        reverse=True,
    )
    removed = 0
    for folder in folders[keep:]:
        try:
            shutil.rmtree(folder)
            removed += 1
        except OSError:
            continue
    return removed
