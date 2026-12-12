"""Read only worktree ownership, even for a different profile that has not upgraded yet."""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path


def tasks(path: Path) -> tuple[set[Path], set[str]]:
    if not path.is_file():
        return set(), set()
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        columns = {name for _, name, *_ in db.execute("PRAGMA table_info(tasks)")}
        if "workspace_path" not in columns:
            return set(), set()
        branch = "branch_name" if "branch_name" in columns else "NULL"
        rows = db.execute(f"SELECT workspace_path, {branch} FROM tasks WHERE status NOT IN "
                          "('archived', 'done', 'failed', 'cancelled')").fetchall()
    return ({Path(folder).expanduser().resolve() for folder, _ in rows if folder},
            {name for _, name in rows if name})


def subagents(profile: Path) -> set[Path]:
    path = profile / "state.db"
    if not path.is_file():
        return set()
    paths: set[Path] = set()
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("PRAGMA table_info(resumable_subagents)").fetchone():
            return paths
        for (raw,) in db.execute(
            "SELECT record_json FROM resumable_subagents WHERE state IN ('running', 'claimed') OR "
            "(state = 'resumable' AND (expires_at IS NULL OR expires_at > ?))", (time.time(),)
        ):
            record = json.loads(raw)
            if not isinstance(record, dict):
                raise ValueError("invalid subagent record")
            folders = record.get("pin_paths") or []
            if not isinstance(folders, list):
                raise ValueError("invalid subagent pins")
            checkout = record.get("worktree")
            if isinstance(checkout, dict):
                folders.append(checkout.get("path"))
            folders.append(record.get("cwd"))
            paths.update(Path(value).resolve() for value in folders if isinstance(value, str) and value)
    return paths
