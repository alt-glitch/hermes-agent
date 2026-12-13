"""What disk-cleanup keeps, decides and deletes, for one profile directory.

Rules: a `test` file is deleted at the end of the turn that tracked it; `temp` after 7 days; `cron-output` after
14 days; empty directories under the profile always. Only listed, never deleted unprompted: `research` older
than 30 days, `chrome-profile` older than 14 days, any file over 500 MB. Scope: the profile directory and
`/tmp/hermes-*`, never anything else. State: `<profile>/disk-cleanup/tracked.json` (with a `.bak` it is restored
from when corrupt) and the audit log `cleanup.log` beside it, where they were under the previous plugin API.

A profile directory that no longer exists (deleted or renamed while a session still points at it) is never
created again: the state directory is made inside it, never with its parents, so that write fails.
"""

import contextlib
import json
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

CATEGORIES = frozenset({"temp", "test", "research", "download", "chrome-profile", "cron-output", "other"})
LARGE_FILE_BYTES = 500 * 1024 * 1024

# Top-level profile folders whose empty subfolders are never swept, and whose directories are never removed
# whole (the profile's state, the user's own trees, kanban's attachments and workspaces).
PROTECTED_TOP = frozenset({
    "logs", "memories", "sessions", "cron", "cronjobs", "cache", "skills", "plugins", "disk-cleanup",
    "optional-skills", "hermes-agent", "backups", "profiles", ".worktrees", "patches", "projects", "skins",
    "themes", "contributors", "workspace", "plans", "home", "kanban"})
# Folders the empty-directory sweep never walks into (a checkout or a venv under the profile is large).
SWEEP_PRUNE = frozenset({".git", "node_modules", "venv", ".venv", "site-packages", "__pycache__"})
# Top-level profile entries never tracked: state, logs, memory, sessions, config and secrets, the user's trees.
NEVER_TRACK_TOP = frozenset({
    "disk-cleanup", "logs", "memories", "sessions", "config.yaml", "skills", "plugins", ".env", "USER.md",
    "MEMORY.md", "SOUL.md", "auth.json", "hermes-agent", "patches", "projects", "skins", "themes", "contributors",
    "profiles", "backups", "optional-skills", "workspace", "plans", "home", "kanban"})
TEST_PREFIXES = ("test_", "tmp_")
TEST_SUFFIXES = (".test.py", ".test.js", ".test.ts", ".test.md")
# A stored category re-checked before it is acted on: an old entry may say `cron-output` for a control-plane
# file or `test` for a file under a protected tree.
RECHECKED = {"cron-output": "", "test": " — under protected tree"}


def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def _git_tracks(path: Path) -> bool:
    """Whether the git repository enclosing *path* tracks it (`:(literal)` so git does not glob the name)."""
    try:
        done = subprocess.run(["git", "-C", str(path.parent), "ls-files", "--error-unmatch", "--",
                               ":(literal)" + path.name], capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


@dataclass(frozen=True, slots=True)
class Profile:
    """One profile directory and the cleanup state kept in it."""

    home: Path

    @property
    def state_dir(self) -> Path:
        return self.home / "disk-cleanup"

    def _state(self, name: str) -> Path:
        self.state_dir.mkdir(exist_ok=True)  # never the profile itself: FileNotFoundError when it is gone
        return self.state_dir / name

    # --- scope ---------------------------------------------------------------------------------------------

    def _root(self) -> Path:
        try:
            return self.home.resolve()
        except (OSError, RuntimeError):
            return self.home

    def is_safe(self, path: Path) -> bool:
        """Only paths under the profile directory or `/tmp/hermes-*` (resolved: a symlink out of either is out)."""
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError):
            return False
        if resolved.is_relative_to(self._root()):
            return True
        try:
            in_tmp = resolved.relative_to(Path("/tmp").resolve())  # macOS resolves /tmp to /private/tmp
        except (ValueError, OSError):
            return False
        return bool(in_tmp.parts) and in_tmp.parts[0].startswith("hermes-")

    def _relative(self, path: Path) -> tuple[str, ...] | None:
        try:
            return path.resolve().relative_to(self._root()).parts
        except (ValueError, OSError, RuntimeError):
            return None

    def _protected_dir(self, path: Path) -> bool:
        """A tracked directory that is the profile itself or lies under a protected top-level folder is never
        removed whole; only its files age out."""
        if not path.is_dir():
            return False
        parts = self._relative(path)
        return parts is not None and (not parts or parts[0] in PROTECTED_TOP)

    def _cron_control(self, path: Path) -> bool:
        """The scheduler's own files (`cron/`, its `output/` root, `jobs.json`, `.tick.lock`): never deleted,
        whatever a stale entry says."""
        try:
            resolved = str(path.resolve())
        except (OSError, RuntimeError):
            return True
        return resolved in {str(base / leaf) for parent in ("cron", "cronjobs") for base in (self._root() / parent,)
                            for leaf in ("", "output", "jobs.json", ".tick.lock")}

    def _git_owned(self, path: Path) -> bool:
        """A `.git` entry on the path below the profile directory, or a repository at or above it that tracks
        the file (a committed `test_*` is a regression test, not scratch). A `.git` above the profile alone
        (a dotfiles repository) does not make untracked scratch git-owned."""
        resolved = path.resolve()
        parents = list(resolved.parents)
        above: list[Path] = []
        root = self._root()
        if root in parents:
            index = parents.index(root)
            parents, above = parents[:index], parents[index:]
        if any((parent / ".git").exists() for parent in parents):
            return True
        return any((parent / ".git").exists() for parent in above) and _git_tracks(resolved)

    def category(self, path: Path) -> str | None:
        """The category to track *path* under, or None when it must not be tracked."""
        if not self.is_safe(path):
            return None
        parts = self._relative(path)
        if parts is not None:
            top = parts[0] if parts else ""
            if top in NEVER_TRACK_TOP or self._protected_dir(path):
                return None
            if top in ("cron", "cronjobs"):
                return "cron-output" if len(parts) >= 3 and parts[1] == "output" else None
            if top == "cache":
                return "temp"
        if path.name.startswith(TEST_PREFIXES) or path.name.endswith(TEST_SUFFIXES):
            return None if self._git_owned(path) else "test"
        return None

    # --- state ---------------------------------------------------------------------------------------------

    def log(self, message: str) -> None:
        """One audit line; a failure to write it never reaches the turn."""
        with contextlib.suppress(OSError):
            stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
            with self._state("cleanup.log").open("a", encoding="utf-8") as out:
                out.write(f"[{stamp}] {message}\n")

    def tracked(self) -> list[dict[str, Any]]:
        file = self._state("tracked.json")
        if not file.exists():
            return []
        try:
            return json.loads(file.read_text(encoding="utf-8-sig"))
        except ValueError:
            backup = file.with_suffix(".json.bak")
            if backup.exists():
                with contextlib.suppress(ValueError, OSError):
                    data = json.loads(backup.read_text(encoding="utf-8-sig"))
                    self.log("WARN: tracked.json corrupted — restored from .bak")
                    return data
            self.log("WARN: tracked.json corrupted, no backup — starting fresh")
            return []

    def save(self, tracked: list[dict[str, Any]]) -> None:
        """`.tmp`, the old file copied to `.bak`, then the rename."""
        file = self._state("tracked.json")
        temp = file.with_suffix(".json.tmp")
        temp.write_text(json.dumps(tracked, indent=2), encoding="utf-8")
        if file.exists():
            shutil.copy2(file, file.with_suffix(".json.bak"))
        temp.replace(file)

    def track(self, raw: str, category: str) -> bool:
        """Start tracking *raw*; True when it was not tracked before."""
        if category not in CATEGORIES:
            self.log(f"WARN: unknown category '{category}', using 'other'")
            category = "other"
        try:
            path = Path(raw).resolve()
        except (OSError, RuntimeError):
            self.log(f"REJECT: {raw} (could not resolve path)")
            return False
        if not path.exists():
            self.log(f"SKIP: {path} (does not exist)")
            return False
        if not self.is_safe(path):
            self.log(f"REJECT: {path} (outside HERMES_HOME)")
            return False
        size = path.stat().st_size if path.is_file() else 0
        tracked = self.tracked()
        if any(item["path"] == str(path) for item in tracked):
            return False
        tracked.append({"path": str(path), "timestamp": datetime.now(UTC).isoformat(), "category": category,
                        "size": size})
        self.save(tracked)
        self.log(f"TRACKED: {path} ({category}, {fmt_size(size)})")
        return True

    def forget(self, raw: str) -> int:
        """Stop tracking *raw* (the file stays); how many entries went."""
        path = Path(raw).resolve()
        tracked = self.tracked()
        kept = [item for item in tracked if Path(item["path"]).resolve() != path]
        removed = len(tracked) - len(kept)
        if removed:
            self.save(kept)
            self.log(f"FORGOT: {path} ({removed} entries)")
        return removed

    # --- decisions -----------------------------------------------------------------------------------------

    def _live(self, tracked: list[dict[str, Any]], *, log_stale: bool = False) -> Iterator[tuple[dict, Path, int]]:
        now = datetime.now(UTC)
        for item in tracked:
            path = Path(item["path"])
            if path.exists():
                yield item, path, (now - datetime.fromisoformat(item["timestamp"])).days
            elif log_stale:
                self.log(f"STALE: {path} (removed from tracking)")

    @staticmethod
    def _automatic(category: str, age: int) -> bool:
        return category == "test" or (category == "temp" and age > 7) or (category == "cron-output" and age > 14)

    @staticmethod
    def _asks(item: dict[str, Any], age: int) -> bool:
        category = item["category"]
        return ((category == "research" and age > 30) or (category == "chrome-profile" and age > 14)
                or item["size"] > LARGE_FILE_BYTES)

    def dry_run(self) -> tuple[list[dict], list[dict]]:
        """(what quick would delete, what only a person may delete), touching nothing."""
        automatic, asks = [], []
        for item, path, age in self._live(self.tracked()):
            category = item["category"]
            if (category == "cron-output" and self.category(path) != "cron-output") or self._protected_dir(path):
                continue
            if self._automatic(category, age):
                automatic.append(item)
            elif self._asks(item, age):
                asks.append(item)
        return automatic, asks

    def _delete(self, item: dict[str, Any]) -> str | None:
        path = Path(item["path"])
        try:
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                shutil.rmtree(path)
        except OSError as error:
            self.log(f"ERROR deleting {path}: {error}")
            return f"{path}: {error}"
        self.log(f"DELETED: {path} ({item['category']}, {fmt_size(item['size'])})")
        return None

    def quick(self) -> dict[str, Any]:
        """The cleanup that needs no one's answer: `{deleted, empty_dirs, freed, errors}`."""
        deleted = freed = 0
        kept: list[dict[str, Any]] = []
        errors: list[str] = []
        for item, path, age in self._live(self.tracked(), log_stale=True):
            category = item["category"]
            if category in RECHECKED and (now := self.category(path)) != category:
                self.log(f"SKIP stale {category} entry: {path} (re-classified as {now!r}{RECHECKED[category]})")
                continue
            if self._cron_control(path):
                self.log(f"SKIP protected cron path: {path}")
                continue
            if self._protected_dir(path):
                self.log(f"SKIPPED: {path} (protected top-level dir)")
                continue
            if not self._automatic(category, age):
                kept.append(item)
                continue
            error = self._delete(item)
            if error is None:
                freed += item["size"]
                deleted += 1
            else:
                errors.append(error)
                kept.append(item)
        empty = self._sweep()
        self.save(kept)
        self.log(f"QUICK_SUMMARY: {deleted} files, {empty} dirs, {fmt_size(freed)}")
        return {"deleted": deleted, "empty_dirs": empty, "freed": freed, "errors": errors}

    @staticmethod
    def _subdirs(folder: Path, skip: frozenset[str]) -> list[Path]:
        try:
            return [c for c in folder.iterdir() if c.is_dir() and not c.is_symlink() and c.name not in skip]
        except OSError:
            return []

    def _sweep(self) -> int:
        """Remove empty folders under the profile, children first, never walking into protected or heavy
        trees (a full walk of a checkout and its venv could stall the gateway for minutes)."""
        removed = 0
        stack = [(top, False) for top in self._subdirs(self.home, PROTECTED_TOP | SWEEP_PRUNE)]
        while stack:
            folder, visited = stack.pop()
            if visited:
                with contextlib.suppress(OSError):
                    if not any(folder.iterdir()):
                        folder.rmdir()
                        removed += 1
                        self.log(f"DELETED: {folder} (empty dir)")
                continue
            stack.append((folder, True))
            stack.extend((child, False) for child in self._subdirs(folder, SWEEP_PRUNE))
        return removed

    def status(self) -> dict[str, Any]:
        tracked = self.tracked()
        categories: dict[str, dict[str, int]] = {}
        for item in tracked:
            row = categories.setdefault(item["category"], {"count": 0, "size": 0})
            row["count"] += 1
            row["size"] += item["size"]
        present = sorted(((i["path"], i["size"], i["category"]) for i in tracked if Path(i["path"]).exists()),
                         key=lambda row: row[1], reverse=True)
        return {"categories": categories, "top10": present[:10], "total_tracked": len(tracked)}


def format_status(status: dict[str, Any]) -> str:
    lines = [f"{'Category':<20} {'Files':>6}  {'Size':>10}", "-" * 40]
    categories = status["categories"]
    for name, row in sorted(categories.items(), key=lambda pair: pair[1]["size"], reverse=True):
        lines.append(f"{name:<20} {row['count']:>6}  {fmt_size(row['size']):>10}")
    if not categories:
        lines.append("(nothing tracked yet)")
    lines += ["", "Top 10 largest tracked files:"]
    if not status["top10"]:
        lines.append("  (none)")
    for rank, (path, size, category) in enumerate(status["top10"], 1):
        lines.append(f"  {rank:>2}. {fmt_size(size):>8}  [{category}]  {path}")
    return "\n".join(lines)
