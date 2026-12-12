"""Inventory the current checkout registrations and local reachability before planning any writes."""

import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from hermes.services.worktrees.archive import Archive, archives
from hermes.services.worktrees.git import Checkout, Git, GitError

_PROTECTED = {"main", "master", "develop", "dev", "trunk"}


@dataclass(frozen=True, slots=True)
class Branch:
    name: str
    verdict: Literal["keep", "delete"]
    reason: str


@dataclass(frozen=True, slots=True)
class External:
    path: str
    branch: str
    locked: bool
    missing: bool


@dataclass(frozen=True, slots=True)
class Tree:
    name: str
    path: str
    branch: str
    age_days: float
    size_mb: int | None
    verdict: Literal["keep", "reap", "reap-archive"]
    reason: str
    untracked: list[str]


@dataclass(frozen=True, slots=True)
class Inventory:
    repo: str
    trees: list[Tree]
    external_trees: list[External]
    branches: list[Branch]
    archives: list[Archive]


def _baseline(repo: Git, branches: dict[str, str], primary: Checkout) -> tuple[str, str] | None:
    remotes = repo.refs("refs/remotes/")
    if remotes:
        for name in ("origin/HEAD", "origin/main", "origin/master"):
            if name in remotes:
                return name, remotes[name]
    else:
        for name in ("main", "master", primary.branch):
            if name in branches:
                return name, branches[name]
    return None


def _unique(repo: Git, upstream: str, oid: str) -> str | None:
    """Only use patch equivalence on linear history. Cherry skips merge commits."""
    ahead = repo.text("rev-list", "--count", f"{upstream}..{oid}")
    if ahead == "0":
        return None
    if int(ahead) > 50:
        return f"{ahead} commits ahead (stale-base lane)"
    if repo.text("rev-list", "--merges", "-1", f"{upstream}..{oid}"):
        return "unmerged history"
    rows = repo.text("cherry", upstream, oid).splitlines()
    if rows and all(row.startswith("- ") for row in rows):
        return None
    return f"{sum(row.startswith('+ ') for row in rows)} unique commit(s) not upstream"


def branches(repo: Git, linked: list[Checkout]) -> tuple[dict[str, str], list[Branch]]:
    tips = repo.refs("refs/heads/")
    baseline = _baseline(repo, tips, linked[0])
    if baseline is None:
        return tips, []
    upstream, sha = baseline
    active = {item.branch for item in linked}
    merged = repo.refs("refs/heads/", "--merged", sha)
    found = []
    for name, tip in tips.items():
        if name in _PROTECTED or name in active:
            found.append(Branch(name, "keep", "protected or checked out"))
        elif merged.get(name) == tip:
            found.append(Branch(name, "delete", f"fully merged into {upstream}"))
        else:
            try:
                reason = _unique(repo, sha, tip)
            except (OSError, GitError):
                reason = "could not verify (git cherry failed)"
            found.append(Branch(name, "keep", reason) if reason else
                         Branch(name, "delete", "all commits patch-equivalent upstream"))
    return tips, found


def size_mb(path: Path) -> int | None:
    try:
        output = subprocess.run(["du", "-sm", str(path)], timeout=15, capture_output=True, check=True)
        return int(output.stdout.split()[0])
    except (subprocess.SubprocessError, OSError, ValueError, IndexError):
        return None


@dataclass(frozen=True, slots=True)
class Inspection:
    checkout: Checkout
    age: float
    changes: tuple[str, ...] = ()
    blocked: str = ""
    published: bool = False

    @property
    def tracked(self) -> bool:
        return any(not entry.startswith("?? ") for entry in self.changes)

    @property
    def untracked(self) -> list[str]:
        return [entry[3:] for entry in self.changes if entry.startswith("?? ")]

    def report(self, days: float | None, *, measure: bool) -> Tree:
        path = self.checkout.path
        amount = size_mb(path) if measure else None
        work = self.untracked
        age = self.age / 86400
        if self.blocked:
            reason = self.blocked
        elif self.tracked:
            reason = "uncommitted tracked changes (real work)"
        elif not self.published:
            reason = "unpushed commits not found upstream"
        elif days is not None and age < days:
            reason = f"reapable but only {age:.1f}d old (--older-than {days:g})"
        else:
            reason = f"merged/pushed; {len(work)} untracked file(s) will be archived" if work else (
                "clean and fully merged/pushed")
            return Tree(path.name, str(path), self.checkout.branch, age, amount,
                        "reap-archive" if work else "reap", reason, work)
        return Tree(path.name, str(path), self.checkout.branch, age, amount, "keep", reason, [])


def inspect(repo: Git, entry: Checkout, baseline: tuple[str, str] | None, now: float) -> Inspection:
    path = entry.path
    age = now - path.lstat().st_mtime
    if re.fullmatch(r"t_[0-9a-f]+", path.name):
        return Inspection(entry, age, blocked="kanban task tree (owned by kanban gc)")
    if entry.locked:
        return Inspection(entry, age, blocked="in use by a running hermes session")
    if (not entry.head or path.is_symlink() or path.parent.is_symlink() or
            (path / ".git").is_symlink() or not (path / ".git").is_file()):
        return Inspection(entry, age, blocked="not a registered linked worktree")
    git = repo.at(path)
    if (git.text("rev-parse", "--show-toplevel") != str(path) or
            git.text("rev-parse", "--path-format=absolute", "--git-common-dir") != str(repo.path / ".git") or
            git.text("rev-parse", "HEAD") != entry.head or git.text("branch", "--show-current") != entry.branch):
        return Inspection(entry, age, blocked="checkout moved during inspection")
    if git.text("for-each-ref", "--count=1", "refs/worktree/", "refs/bisect/", "refs/rewritten/"):
        return Inspection(entry, age, blocked="per-worktree refs")
    admin = Path(git.text("rev-parse", "--absolute-git-dir"))
    if any((admin / item).exists() for item in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "index.lock",
                                               "rebase-apply", "rebase-merge", "sequencer", "modules")):
        return Inspection(entry, age, blocked="unfinished operation or local submodule repository")
    status = git.text("status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", "--ignored=matching")
    changes = tuple(item for item in status.split("\0") if item)
    if any(item.startswith("!! ") for item in changes):
        return Inspection(entry, age, blocked="ignored files cannot be archived")
    if any(item.endswith("/") for item in changes):
        return Inspection(entry, age, blocked="embedded repository cannot be archived")
    files = git.text("ls-files", "-vsz").split("\0")
    if any(item and (not item.startswith("H ") or item.startswith("H 160000")) for item in files):
        return Inspection(entry, age, blocked="submodule, conflicted or hidden index entry")
    published = bool(repo.refs("refs/remotes/", "--contains", entry.head))
    if not published and baseline:
        published = _unique(repo, baseline[1], entry.head) is None
    return Inspection(entry, age, changes, published=published)


def inspections(repo: Git, linked: list[Checkout]) -> list[Inspection]:
    folder = repo.path / ".worktrees"
    if not folder.is_dir() or folder.is_symlink():
        return []
    baseline = _baseline(repo, repo.refs("refs/heads/"), linked[0])
    registered = {entry.path: entry for entry in linked[1:]}
    now = time.time()
    result = []
    for path in sorted(folder.iterdir()):
        if path.is_dir():
            entry = registered.get(path, Checkout(path, "", "", False))
            try:
                result.append(inspect(repo, entry, baseline, now))
            except (GitError, OSError) as error:
                result.append(Inspection(entry, 0, blocked=f"could not verify checkout: {error}"))
    return result


def external(repo: Git, linked: list[Checkout]) -> list[External]:
    return [External(str(c.path), c.branch or f"detached @{c.head[:10]}", c.locked, not c.path.exists())
            for c in linked[1:] if not c.path.is_relative_to(repo.path / ".worktrees")]


def audit(repo: Git, days: float | None) -> Inventory:
    linked = repo.checkouts()
    trees = [item.report(days, measure=True) for item in inspections(repo, linked)]
    _, local = branches(repo, linked)
    return Inventory(str(repo.path), trees, external(repo, linked), local, archives(repo))
