"""Git against the shared shadow store, and the store's on-disk names.

Every call sets `GIT_DIR` to the store, `GIT_WORK_TREE` to the project and (where it stages)
`GIT_INDEX_FILE` to the project's own index, so nothing lands in the user's tree. No user or system
git config is read: a signing hook or a credential helper would prompt in the middle of a write.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.core.scalars import parse_int

logger = logging.getLogger(__name__)

# The layout under `<home>/checkpoints/` (a file format on users' disks, as `main` writes it).
STORE = "store"
REFS = "refs/hermes"
INDEXES, PROJECTS, LEDGERS = "indexes", "projects", "ledgers"
LEGACY_PREFIX = "legacy-"
PRUNE_MARKER = ".last_prune"
GC_PENDING = ".gc-pending"
TAKEN_AT = "Hermes-Taken-At"           # commit-body line: the exact time a snapshot was taken

DEFAULT_EXCLUDES = (
    "node_modules/", "dist/", "build/", "target/", "out/", ".next/", ".nuxt/",
    "__pycache__/", "*.pyc", "*.pyo", ".cache/", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/", "coverage/",
    ".coverage",
    ".venv/", "venv/", "env/",
    ".git/", ".hg/", ".svn/",
    ".worktrees/",
    "*.so", "*.dylib", "*.dll", "*.o", "*.a", "*.jar", "*.class", "*.exe", "*.obj",
    "*.mp4", "*.mov", "*.mkv", "*.webm", "*.zip", "*.tar", "*.tar.gz", "*.tgz", "*.7z", "*.rar", "*.iso",
    ".env", ".env.*", ".env.local", ".env.*.local",
    ".DS_Store", "Thumbs.db",
    "*.log",
    "chrome_cdp_profile/", "agent-browser-chrome-*/",
)
EXCLUDE_TEXT = "\n".join(DEFAULT_EXCLUDES) + "\n"


def project_hash(workdir: Path) -> str:
    """A project's key in the store: sha256 of its absolute path, 16 hex digits."""
    return hashlib.sha256(str(workdir).encode()).hexdigest()[:16]


def ref_name(key: str) -> str:
    return f"{REFS}/{key}"


class GitError(RuntimeError):
    """A git step the operation cannot go on without failed."""


@dataclass(frozen=True, slots=True)
class Out:
    ok: bool
    out: str
    err: str


@dataclass(frozen=True, slots=True)
class Git:
    """Git bound to one store. *environ* is the session's environment (PATH, HOME, locale)."""

    store: Path
    environ: Mapping[str, str]
    timeout: float = 30.0

    @classmethod
    def at(cls, store: Path, environ: Mapping[str, str]) -> Git:
        seconds = parse_int(environ.get("HERMES_CHECKPOINT_TIMEOUT"), 30)
        return cls(store, environ, float(max(10, min(60, seconds))))

    def env(self, work: Path | None, index: Path | None = None) -> dict[str, str]:
        env = {k: v for k, v in self.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        if work is not None:
            env.update(GIT_DIR=str(self.store), GIT_WORK_TREE=str(work))
        if index is not None:
            env["GIT_INDEX_FILE"] = str(index)
        return env

    def run(self, args: Sequence[str], work: Path, *, index: Path | None = None,
            extra: Mapping[str, str] | None = None, timeout: float | None = None) -> Out:
        """One git call; NUL-separated output (`-z`) is kept whole, other output is stripped."""
        if not work.is_dir():
            return Out(False, "", f"working directory not found: {work}")
        git = shutil.which("git", path=self.environ.get("PATH"))
        if git is None:
            return Out(False, "", "git is not installed or not on PATH")
        env = self.env(work, index) | dict(extra or {})
        try:
            done = subprocess.run([git, *args], capture_output=True, env=env, cwd=work, stdin=subprocess.DEVNULL,
                                  timeout=timeout or self.timeout, check=False)
        except subprocess.TimeoutExpired:
            return Out(False, "", f"git timed out after {timeout or self.timeout}s: git {' '.join(args)}")
        except OSError as exc:
            return Out(False, "", str(exc))
        raw = "-z" in args
        out = os.fsdecode(done.stdout) if raw else done.stdout.decode("utf-8", "replace").strip()
        return Out(done.returncode == 0, out, done.stderr.decode("utf-8", "replace").strip())

    def out(self, args: Sequence[str], work: Path, *, index: Path | None = None) -> str:
        """stdout of a call that succeeded, else ""."""
        done = self.run(args, work, index=index)
        return done.out if done.ok else ""

    def must(self, args: Sequence[str], work: Path, *, index: Path | None = None,
             extra: Mapping[str, str] | None = None, timeout: float | None = None) -> str:
        done = self.run(args, work, index=index, extra=extra, timeout=timeout)
        if not done.ok:
            raise GitError(f"checkpoint {args[0]} failed: {done.err}")
        return done.out

    def tip(self, ref: str, work: Path) -> str | None:
        return self.out(["rev-parse", "--verify", ref + "^{commit}"], work) or None

    def init(self) -> str | None:
        """Make the bare store with its config and excludes; an existing store gets the current
        excludes. Returns an error message, or None."""
        if (self.store / "HEAD").exists():
            write_excludes(self.store)
            return None
        for sub in (self.store, self.store / INDEXES, self.store / PROJECTS):
            sub.mkdir(parents=True, exist_ok=True)
        git = shutil.which("git", path=self.environ.get("PATH"))
        if git is None:
            return "Shadow store init failed: git is not installed or not on PATH"
        try:
            done = subprocess.run([git, "init", "--bare", str(self.store)], capture_output=True, env=self.env(None),
                                  stdin=subprocess.DEVNULL, timeout=self.timeout, check=False)
        except (subprocess.TimeoutExpired, OSError) as exc:
            return f"Shadow store init failed: {exc}"
        if done.returncode != 0:
            return f"Shadow store init failed: {done.stderr.decode('utf-8', 'replace').strip()}"
        for key, value in (("user.email", "hermes@local"), ("user.name", "Hermes Checkpoint"),
                           ("commit.gpgsign", "false"), ("tag.gpgSign", "false"), ("gc.auto", "0")):
            self.run(["config", key, value], self.store.parent)
        write_excludes(self.store)
        return None


def write_excludes(store: Path) -> None:
    exclude = store / "info" / "exclude"
    try:
        if exclude.is_file() and exclude.read_text(encoding="utf-8-sig") == EXCLUDE_TEXT:
            return
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(EXCLUDE_TEXT, encoding="utf-8")
    except OSError as exc:
        logger.debug("could not write checkpoint excludes: %s", exc)


def dir_size(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            try:
                if p.is_file():
                    total += p.stat().st_size
            except OSError:
                continue
    except OSError:
        pass
    return total
