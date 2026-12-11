"""History rewrites that bound the store: the snapshot count per project, and its total size.

A rewrite keeps each kept snapshot's tree, dates and whole message, and moves the ref only from the
tip it read (a snapshot published meanwhile is never overwritten). On the take path the repack is
deferred (`.gc-pending`): a `git gc` on a large store takes tens of seconds and would hold the
tool call that asked for the snapshot; the periodic prune reclaims.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path

from hermes.agent.checkpoints.shadow_git import GC_PENDING, REFS, Git, GitError, dir_size


@dataclass(frozen=True, slots=True)
class Pruner:
    git: Git
    work: Path                         # any existing directory git may run in

    def _git(self, *args: str, extra: dict[str, str] | None = None, timeout: float | None = None) -> str:
        return self.git.must(list(args), self.work, extra=extra, timeout=timeout)

    def reclaim(self) -> None:
        self._git("reflog", "expire", "--expire=now", "--all")
        self._git("gc", "--prune=now", "--quiet", timeout=self.git.timeout * 3)
        for name in ("refs/heads", "branches"):  # a bare store whose refs gc packed must stay a repository
            (self.git.store / name).mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            (self.git.store / GC_PENDING).unlink()

    def gc_pending(self) -> bool:
        return (self.git.store / GC_PENDING).exists()

    def _commits(self, ref: str) -> list[str]:
        commits = self._git("rev-list", "--reverse", ref).splitlines()
        if not commits:
            raise GitError(f"checkpoint ref has no readable history: {ref}")
        return commits

    def _refs(self) -> list[str]:
        return self._git("for-each-ref", "--format=%(refname)", REFS).splitlines()

    def _rewrite(self, ref: str, original: list[str], keep: list[str], *, gc: bool) -> None:
        parent: str | None = None
        for sha in keep:
            fields = self._git("log", "-1", "--format=%T%x00%aI%x00%cI%x00%B", sha).split("\x00", 3)
            if len(fields) != 4:
                raise GitError(f"invalid checkpoint metadata: {sha}")
            tree, authored, committed, message = fields
            parents = ["-p", parent] if parent else []
            parent = self._git("commit-tree", tree, "--no-gpg-sign", "-m", message, *parents,
                               extra={"GIT_AUTHOR_DATE": authored, "GIT_COMMITTER_DATE": committed})
            if not parent:
                raise GitError("commit-tree returned no checkpoint identity")
        if parent is None:
            raise GitError("cannot remove a project's last snapshot")
        self._git("update-ref", ref, parent, original[-1])
        if gc:
            self.reclaim()
        else:
            with contextlib.suppress(OSError):
                (self.git.store / GC_PENDING).touch()

    def trim(self, ref: str, keep: int) -> None:
        """At most *keep* snapshots on *ref*, the newest."""
        commits = self._commits(ref)
        if len(commits) > max(1, keep):
            self._rewrite(ref, commits, commits[-max(1, keep):], gc=False)

    def drop_one_round(self, cap_bytes: int) -> bool:
        """Over the cap on the take path: drop the oldest snapshot of every project once. While a
        repack is pending the measured size cannot have moved, so no second round runs on it."""
        if cap_bytes <= 0 or self.gc_pending() or dir_size(self.git.store) <= cap_bytes:
            return False
        changed = False
        for ref in self._refs():
            commits = self._commits(ref)
            if len(commits) > 1:
                self._rewrite(ref, commits, commits[1:], gc=False)
                changed = True
        return changed

    def enforce_size(self, cap_bytes: int) -> bool:
        """The periodic prune: repack, then drop oldest snapshots round-robin (repacking after each,
        the only way the size moves) until the store fits; at most 20 rounds. Whether it fits."""
        if cap_bytes <= 0 or dir_size(self.git.store) <= cap_bytes:
            return True
        self.reclaim()
        if dir_size(self.git.store) <= cap_bytes:
            return True
        refs = self._refs()
        for _ in range(20):
            changed = False
            for ref in refs:
                commits = self._commits(ref)
                if len(commits) <= 1:
                    continue
                self._rewrite(ref, commits, commits[1:], gc=True)
                changed = True
                if dir_size(self.git.store) <= cap_bytes:
                    return True
            if not changed:
                break
        return False
