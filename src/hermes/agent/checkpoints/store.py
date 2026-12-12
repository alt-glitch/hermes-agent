"""`CheckpointStore`: snapshots of working directories in one shared shadow git store.

    <home>/checkpoints/store/          a bare git repository shared by every project
        refs/hermes/<hash16>           a project's newest snapshot (`hash16`: sha256 of its path)
        indexes/<hash16>               the project's own index
        projects/<hash16>.json         {workdir, created_at, last_touch, parent identity}
        ledgers/<hash16>.json          {path: {sha256, ts}}: what the agent last wrote to each file
        info/exclude                   the default excludes
    <home>/.checkpoints.lock           held (never waited for) by every operation on the store

A snapshot commit's subject is its reason ("before write_file"); its body records the exact time it
was taken. A restore first snapshots the present tree (the undo of the undo). A safe restore puts
back only files whose content is still what the agent wrote; the rest are the user's and are kept.
"""

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import time
from collections.abc import Generator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from hermes.agent.checkpoints.limits import Limits
from hermes.agent.checkpoints.retention import Pruner
from hermes.agent.checkpoints.shadow_git import (
    INDEXES,
    LEDGERS,
    LEGACY_PREFIX,
    PROJECTS,
    PRUNE_MARKER,
    STORE,
    TAKEN_AT,
    Git,
    GitError,
    project_hash,
    ref_name,
)
from hermes.core.fs import MISSING, FileLock, LockTimeout, atomic_write, read_json, write_json

if TYPE_CHECKING:
    from hermes.core.home import Home

logger = logging.getLogger(__name__)

MAX_FILES = 50_000                     # a tree with more files than this is never snapshotted
LEDGER_MAX = 2000
MARKERS = (".git", "pyproject.toml", "package.json", "Cargo.toml", "go.mod", "Makefile", "pom.xml", ".hg", "Gemfile")
_HASH = re.compile(r"^[0-9a-fA-F]{4,64}$")


@dataclass(frozen=True, slots=True)
class Checkpoint:
    hash: str
    short_hash: str
    timestamp: str                     # ISO 8601, the snapshot's git author time
    reason: str
    files_changed: int = 0             # against the snapshot before it
    insertions: int = 0
    deletions: int = 0
    workdir: str | None = None         # set in the every-project listing


@dataclass(frozen=True, slots=True)
class CheckpointDiff:
    stat: str                          # `git diff --stat` from the snapshot to the present tree
    diff: str


@dataclass(frozen=True, slots=True)
class Restored:
    restored_to: str                   # the snapshot's first 8 hex digits
    reason: str                        # its subject
    directory: str
    file: str | None = None
    restored_files: tuple[str, ...] | None = None   # a safe restore: what it put back
    skipped_user_edits: tuple[str, ...] = ()        # changed by someone else since the agent wrote them
    skipped_oversize: tuple[str, ...] = ()          # over the size cap: no snapshot holds them
    failed_deletes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Rollback:
    """A conversation's `/rollback`: what the restore did, and whether the newest chat turn was
    taken back with it (it made or followed the snapshot, so the model would remember edits that
    are no longer there)."""

    restored: Restored
    turn_undone: bool


class CheckpointError(Exception):
    """A list, diff or restore that could not be done; the message is what the user is shown."""


class CheckpointsOff(Exception):
    """Checkpoints are not enabled for this conversation (`checkpoints.enabled`, `--checkpoints`)."""


class CheckpointStore:
    """The store of one profile (`<home>/checkpoints`). Safe from any thread and process: each
    operation holds the store lock, and one that finds it held fails instead of waiting."""

    def __init__(self, base: Path, environ: Mapping[str, str], limits: Limits | None = None) -> None:
        limits = limits or Limits()
        self.base = base
        self.store = base / STORE
        self.git = Git.at(self.store, environ)
        self.limits = limits
        self._user_home = Path(environ.get("HOME") or Path.home()).resolve()

    @classmethod
    def of(cls, home: Home, environ: Mapping[str, str], limits: Limits | None = None) -> CheckpointStore:
        """The store of the profile at *home*."""
        return cls(home.path / "checkpoints", environ, limits)

    # --- taking ---------------------------------------------------------------------------------

    def take(self, workdir: Path, reason: str) -> bool:
        """Snapshot *workdir* unless nothing changed since its last snapshot. False when skipped or
        failed (never raises: a snapshot must not fail the tool call it precedes)."""
        work = workdir.expanduser().resolve()
        if self.too_broad(work):
            return False
        try:
            with self.locked():
                return self._take(work, reason, prune=True)
        except (CheckpointError, GitError, OSError) as exc:
            logger.debug("checkpoint of %s skipped: %s", work, exc)
            return False

    def too_broad(self, work: Path) -> bool:
        """`/`, the user's home and its ancestors are never a project and always huge."""
        return work in {Path("/"), self._user_home, *self._user_home.parents}

    def owner(self, path: Path) -> Path:
        """The project a file belongs to: the deepest snapshotted root holding it, else the nearest
        directory with a project marker below the user's home, else its own directory."""
        path = path.expanduser().resolve()
        candidate = path if path.is_dir() else path.parent
        owners = [root for root in (Path(m["workdir"]) for m in self.projects() if m.get("workdir"))
                  if candidate.is_relative_to(root)]
        if owners:
            return max(owners, key=lambda root: len(root.parts))
        broad = {self._user_home, *self._user_home.parents}
        check = candidate
        while check != check.parent and check not in broad:
            if any((check / marker).exists() for marker in MARKERS):
                return check
            check = check.parent
        return candidate

    def record_write(self, path: Path) -> None:
        """Note the content the agent just wrote to *path* (what a safe restore may revert)."""
        path = path.expanduser().resolve()
        if (digest := _sha256(path)) is None:
            return
        try:
            with self.locked():
                ledger = self.store / LEDGERS / f"{project_hash(self.owner(path))}.json"
                current = read_json(ledger)
                # An unreadable ledger is replaced: its entries cannot vouch for anything anyway.
                entries: dict[str, Any] = current if isinstance(current, dict) else {}
                entries[str(path)] = {"sha256": digest, "ts": time.time()}
                if len(entries) > LEDGER_MAX:
                    entries = dict(sorted(entries.items(), key=_entry_time, reverse=True)[:LEDGER_MAX])
                ledger.parent.mkdir(parents=True, exist_ok=True)
                write_json(ledger, entries, indent=None)
        except (CheckpointError, OSError) as exc:
            logger.debug("agent-write ledger not updated for %s: %s", path, exc)

    def _take(self, work: Path, reason: str, *, prune: bool) -> bool:
        if (error := self._init()) is not None:
            logger.debug("checkpoint store init failed: %s", error)
            return False
        self._touch(work)
        if _file_count(work) > MAX_FILES:
            return False
        key = project_hash(work)
        index, ref = self.store / INDEXES / key, ref_name(key)
        tip = self.git.tip(ref, work)
        if index.exists() and tip:
            self.git.run(["read-tree", tip], work, index=index)
        else:
            index.unlink(missing_ok=True)
            index.parent.mkdir(parents=True, exist_ok=True)
        if not (self._unstage(work, index) and self._stage(work, index)):
            return False
        if tip:
            if self.git.run(["diff-index", "--cached", "--quiet", tip], work, index=index).ok:
                return False
        elif not self.git.out(["ls-files", "--cached"], work, index=index).strip():
            return False
        tree = self.git.out(["write-tree"], work, index=index)
        if not tree:
            return False
        nested = _gitlinks(self.git.out(["ls-tree", "-r", "-z", tree], work))
        if nested:  # listings show the subject only: keep the note on its one line
            reason = " ".join(line.strip() for line in reason.splitlines() if line.strip()) + _nested_note(nested)
        message = f"{reason}\n\n{TAKEN_AT}: {time.time():.6f}"
        parents = ["-p", tip] if tip else []
        commit = self.git.out(["commit-tree", tree, *parents, "-m", message, "--no-gpg-sign"], work, index=index)
        if not commit or not self.git.run(["update-ref", ref, commit, *([tip] if tip else [])], work).ok:
            return False
        if prune:
            self._prune(work, ref)
        return True

    def _unstage(self, work: Path, index: Path) -> bool:
        """An index seeded from an older snapshot keeps paths `add -A` would no longer stage: the
        store itself (a project holding the home) and paths excluded since."""
        if paths := self._store_paths(work):
            self.git.run(["rm", "--cached", "-r", "-f", "-q", "--ignore-unmatch", "--", *paths], work, index=index)
        listed = self.git.run(["ls-files", "--cached", "--ignored", "-z",
                               f"--exclude-from={self.store / 'info' / 'exclude'}"], work, index=index)
        if not listed.ok:
            return False
        stale = [p for p in listed.out.split("\x00") if p]
        return all(self.git.run(["rm", "--cached", "-f", "-q", "--ignore-unmatch", "--", *stale[i:i + 200]], work,
                                index=index, extra={"GIT_LITERAL_PATHSPECS": "1"}).ok
                   for i in range(0, len(stale), 200))

    def _stage(self, work: Path, index: Path) -> bool:
        """`add -A` without the store and without opening any file over the size cap."""
        args, spec = ["add", "-A", *_excluding(self._store_paths(work))], None
        if self.limits.max_file_size_mb > 0:
            listed = self.git.run(["ls-files", "--cached", "--others", "--exclude-standard", "-z"], work, index=index)
            if not listed.ok:
                return False
            if oversize := [rel for rel in listed.out.split("\x00") if rel and self._oversize(work / rel)]:
                fd, name = tempfile.mkstemp(prefix="hermes-checkpoint-", suffix=".pathspec", dir=self.store)
                with os.fdopen(fd, "wb") as handle:  # git takes no command-line pathspec beside this file
                    for rel in (*oversize, *self._store_paths(work)):
                        handle.write(os.fsencode(f":(exclude,top,literal){rel}") + b"\x00")
                spec = Path(name)
                args = ["add", "-A", f"--pathspec-from-file={spec}", "--pathspec-file-nul"]
        try:
            if not self.git.run(args, work, index=index, timeout=self.git.timeout * 2).ok:
                return False
        finally:
            if spec is not None:
                spec.unlink(missing_ok=True)
        if self.limits.max_file_size_mb <= 0:
            return True
        staged = [p for p in self.git.out(["ls-files", "--cached", "-z"], work, index=index).split("\x00") if p]
        big = [rel for rel in staged if self._oversize(work / rel)]
        return all(self.git.run(["update-index", "--force-remove", "--", *big[i:i + 200]], work, index=index).ok
                   for i in range(0, len(big), 200))

    def _oversize(self, path: Path) -> bool:
        cap = self.limits.max_file_size_mb * 1024 * 1024
        try:
            return cap > 0 and path.stat().st_size > cap
        except OSError:
            return False

    def _prune(self, work: Path, ref: str) -> None:
        pruner = Pruner(self.git, work)
        try:
            pruner.trim(ref, self.limits.max_snapshots)
            if pruner.drop_one_round(self.limits.max_total_size_mb * 1024 * 1024):
                logger.warning("Checkpoint store exceeded checkpoints.max_total_size_mb (%d MB): dropped the oldest "
                               "snapshot of every project; the next prune reclaims the space",
                               self.limits.max_total_size_mb)
        except (GitError, OSError) as exc:
            logger.warning("Checkpoint pruning stopped: %s", exc)

    # --- reading --------------------------------------------------------------------------------

    def checkpoints(self, workdir: Path) -> list[Checkpoint]:
        """*workdir*'s snapshots, newest first (at most `max_snapshots`)."""
        work = workdir.expanduser().resolve()
        if not (self.store / "HEAD").exists():
            return []
        log = self.git.out(["log", ref_name(project_hash(work)), "--format=%H|%h|%aI|%s", "-n",
                            str(self.limits.max_snapshots)], work)
        found = []
        for line in log.splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                stat = self.git.out(["diff", "--shortstat", f"{parts[0]}~1", parts[0]], work)
                found.append(Checkpoint(parts[0], parts[1], parts[2], parts[3], *_shortstat(stat)))
        return found

    def all_checkpoints(self) -> list[Checkpoint]:
        """Every project's snapshots, newest first, each with its `workdir`."""
        if not (self.store / "HEAD").exists():
            return []
        found = [replace(c, workdir=meta["workdir"]) for meta in self.projects() if meta.get("workdir")
                 for c in self.checkpoints(Path(meta["workdir"]))]
        return sorted(found, key=lambda c: c.timestamp, reverse=True)

    def projects(self) -> list[dict[str, Any]]:
        """Each `projects/<hash>.json`, with its hash under `_hash`."""
        found = []
        for path in sorted((self.store / PROJECTS).glob("*.json")):
            meta = read_json(path)
            if isinstance(meta, dict):
                found.append({**meta, "_hash": path.stem})
        return found

    def taken_at(self, workdir: Path, commit: str) -> tuple[float, bool] | None:
        """When *commit* was taken: `(time, True)` from its body, else `(git second, False)` (a
        snapshot from before the body recorded it); None when unreadable."""
        if not commit or not (self.store / "HEAD").exists():
            return None
        out = self.git.out(["log", "-1", "--format=%at%x00%B", commit], workdir.expanduser().resolve())
        second, _, body = out.partition("\x00")
        return _snapshot_time(second, body)

    def changed_since(self, workdir: Path, since: float) -> list[str]:
        """Files changed since the first pre-edit snapshot within the undone turns.

        The model can take several seconds to call its first tool. The last snapshot
        before the user message belongs to the preceding turn and includes its edits.
        """
        work = workdir.expanduser().resolve()
        log = self.git.out(["log", ref_name(project_hash(work)), "-z", "--format=%T%x00%at%x00%B", "-n",
                            str(self.limits.max_snapshots)], work) if (self.store / "HEAD").exists() else ""
        # Walk in ancestry order, even when several commits have the same Git second.
        fields = iter(log.split("\x00"))
        tree = None
        for candidate, second, body in zip(fields, fields, fields, strict=False):
            taken = _snapshot_time(second, body)
            if taken and taken[0] >= (since if taken[1] else int(since)):
                tree = candidate
        if tree is None:
            return []
        excluded = _excluding(self._store_paths(work))
        with tempfile.TemporaryDirectory(prefix="undo-hint-", dir=self.store) as scratch:
            index = Path(scratch) / "index"
            if not self.git.run(["read-tree", tree], work, index=index).ok:
                return []
            changed = self.git.run(["diff", "--name-only", "-z", *excluded], work, index=index)
            new = self.git.run(["ls-files", "--others", "--exclude-standard", "-z", *excluded], work, index=index)
        if not (changed.ok and new.ok):
            return []
        return sorted({p for p in f"{changed.out}\x00{new.out}".split("\x00") if p})

    def diff(self, workdir: Path, commit: str) -> CheckpointDiff:
        """What changed from snapshot *commit* to the present tree. Raises `CheckpointError`."""
        with self.locked():
            work = self._checked(workdir, commit)
            index = self.store / INDEXES / project_hash(work)
            self.git.run(["add", "-A", *_excluding(self._store_paths(work))], work, index=index,
                         timeout=self.git.timeout * 2)
            excluded = _excluding(self._store_paths(work))
            stat = self.git.run(["diff", "--stat", commit, "--cached", *excluded], work, index=index)
            body = self.git.run(["diff", commit, "--cached", "--no-color", *excluded], work, index=index)
            self.git.run(["read-tree", ref_name(project_hash(work))], work, index=index)
            if not stat.ok and not body.ok:
                raise CheckpointError("Could not generate diff")
            return CheckpointDiff(stat.out if stat.ok else "", body.out if body.ok else "")

    # --- restoring ------------------------------------------------------------------------------

    def restore(self, workdir: Path, commit: str, *, file: str | None = None, safe: bool = False) -> Restored:
        """Put *workdir* (or one *file* in it) back as snapshot *commit* holds it, after snapshotting
        the present tree. *safe* (whole tree only) keeps every file the agent did not write last.
        Raises `CheckpointError`."""
        with self.locked():
            work = self._checked(workdir, commit, file)
            listed = self.git.run(["ls-tree", "-r", "-z", commit], work)
            if not listed.ok:
                raise CheckpointError(f"Could not inspect checkpoint: {listed.err}")
            if blocked := _blocking(_gitlinks(listed.out), work, file):
                raise CheckpointError("Checkpoint contains nested git repositories that were not captured "
                                      f"({', '.join(blocked)}); rollback was not performed")
            plan = self._plan(work, commit) if safe and file is None else None
            if plan is not None and not plan[0]:
                return Restored(commit[:8], "nothing to restore (all changed files were user-edited)", str(work),
                                restored_files=(), skipped_user_edits=tuple(plan[1]))
            self._take(work, f"pre-rollback snapshot (restoring to {commit[:8]})", prune=False)
            done = self._put_back(work, commit, file, plan[0] if plan else None)
            reason = self.git.run(["log", "--format=%s", "-1", commit], work)
            result = Restored(commit[:8], reason.out if reason.ok else "unknown", str(work), file)
            if plan is not None:
                kept, failed = done
                result = replace(result, restored_files=tuple(r for r in plan[0] if r not in {*kept, *failed}),
                                 skipped_user_edits=tuple(plan[1]), skipped_oversize=tuple(kept),
                                 failed_deletes=tuple(failed))
            # the snapshot just taken may now push the chosen one out; only after the checkout
            self._prune(work, ref_name(project_hash(work)))
            return result

    def _put_back(self, work: Path, commit: str, file: str | None,
                  paths: list[str] | None) -> tuple[list[str], list[str]]:
        """Check the snapshot out; for a safe restore only *paths*, deleting those it does not hold
        (files the agent created) unless the size cap kept them out of every snapshot. Returns the
        paths kept for size and the ones that could not be deleted."""
        kept: list[str] = []
        failed: list[str] = []
        if paths is None:
            target = [file or ".", *_excluding(self._store_paths(work))[1:]]
            done = self.git.run(["checkout", commit, "--", *target], work, timeout=self.git.timeout * 2,
                                index=self.store / INDEXES / project_hash(work))
        else:
            present = []
            for rel in paths:
                if self.git.run(["cat-file", "-e", f"{commit}:{rel}"], work).ok:
                    present.append(rel)
                elif self._oversize(work / rel):
                    kept.append(rel)
                else:
                    try:
                        if (work / rel).is_file() or (work / rel).is_symlink():
                            (work / rel).unlink()
                    except OSError as exc:
                        logger.warning("Safe restore: could not remove %s: %s", rel, exc)
                        failed.append(rel)
            done = self.git.run(["checkout", commit, "--", *present], work, timeout=self.git.timeout * 2,
                                index=self.store / INDEXES / project_hash(work),
                                extra={"GIT_LITERAL_PATHSPECS": "1"}) if present else None
        if done is not None and not done.ok:
            raise CheckpointError(f"Restore failed: {done.err}")
        return kept, failed

    def _plan(self, work: Path, commit: str) -> tuple[list[str], list[str]] | None:
        """A safe restore's split of the changed files into (revert, keep); None when no ledger was
        ever written here (a store from before the ledger: everything is reverted, as before).
        An unreadable ledger vouches for nothing: every changed file is kept."""
        key = project_hash(work)
        index = self.store / INDEXES / key
        self.git.run(["add", "-A", *_excluding(self._store_paths(work))], work, index=index,
                     timeout=self.git.timeout * 2)
        names = self.git.run(["diff", "--name-only", "-z", commit, "--cached",
                              *_excluding(self._store_paths(work))], work, index=index)
        self.git.run(["read-tree", ref_name(key)], work, index=index)
        if not names.ok:
            raise CheckpointError(f"Could not compute changed files: {names.err}")
        ledger = read_json(self.store / LEDGERS / f"{project_hash(self.owner(work))}.json")
        if ledger is MISSING or ledger == {}:
            return None
        entries: dict[str, Any] = ledger if isinstance(ledger, dict) else {}
        revert: list[str] = []
        keep: list[str] = []
        for rel in (p for p in names.out.split("\x00") if p):
            entry = entries.get(str(work / rel))
            recorded = entry.get("sha256") if isinstance(entry, dict) else None
            current = _sha256(work / rel)
            (revert if recorded is not None and current in (None, recorded) else keep).append(rel)
        return revert, keep

    # --- the store ------------------------------------------------------------------------------

    @contextlib.contextmanager
    def locked(self) -> Generator[None]:
        """Hold the store lock (`<home>/.checkpoints.lock`, `main`'s too) for a whole operation.
        Raises `CheckpointError` at once when another holds it: nothing waits on a `git gc`."""
        base = self.base.resolve()
        base.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(base.with_name(f".{base.name}.lock"), timeout=0)
        try:
            lock.acquire()
        except LockTimeout:
            raise CheckpointError(f"checkpoint store is busy: {base}") from None
        try:
            yield
        finally:
            lock.release()

    def move_profile(self, previous: Path) -> tuple[int, int]:
        """Rekey projects after a profile move. Return counts of successes and failures.

        Only an existing directory inside this profile moved. Keep external projects and
        absent worktrees on their original keys. A retry can find newer snapshots under
        the new key, in which case those snapshots and their ledger entries must win.
        """
        if not (self.store / "HEAD").exists():
            return 0, 0
        old, new = previous.resolve(), self.base.parent.resolve()
        if old == new:
            return 0, 0
        moved = errors = 0
        try:
            if self.base.is_symlink() or self.store.is_symlink() or any(
                    (self.store / name).is_symlink() for name in (PROJECTS, LEDGERS, INDEXES, "refs", "refs/hermes")):
                raise CheckpointError("linked checkpoint store")
            with self.locked():
                self.git.must(["rev-parse", "--git-dir"], self.base)
                for meta in self.projects():
                    if not isinstance(raw := meta.get("workdir"), str):
                        continue
                    source = Path(raw)
                    if not source.is_relative_to(old):
                        continue
                    work = new / source.relative_to(old)
                    if not work.is_dir():
                        continue
                    try:
                        if work.resolve() != work or meta.pop("_hash") != project_hash(source):
                            raise CheckpointError("checkpoint path does not match project")
                        self._move_project(meta, source, work)
                        moved += 1
                    except (OSError, CheckpointError, GitError, ValueError, TypeError) as exc:
                        logger.warning("Could not relocate checkpoints for %s: %s", work, exc)
                        errors += 1
        except (OSError, CheckpointError, GitError) as exc:
            logger.warning("Could not open checkpoints for %s: %s", new, exc)
            errors += 1
        return moved, errors

    def _move_project(self, meta: dict[str, Any], source: Path, work: Path) -> None:
        old, new = project_hash(source), project_hash(work)
        old_ref, new_ref = ref_name(old), ref_name(new)
        tip, successor = self.git.tip(old_ref, work), self.git.tip(new_ref, work)
        if tip and successor and not self.git.run(["merge-base", "--is-ancestor", tip, successor], work).ok:
            raise CheckpointError("the destination holds unrelated history")
        projects, ledgers = self.store / PROJECTS, self.store / LEDGERS
        target = projects / f"{new}.json"
        prior, current = ledgers / f"{old}.json", ledgers / f"{new}.json"
        if any(path.is_symlink() for path in (prior, current, target)):
            raise CheckpointError("linked checkpoint metadata")
        if not target.exists():
            meta.update(workdir=str(work), **_parent_identity(work))
            atomic_write(target, json.dumps(meta))
        if prior.exists():
            entries, later = read_json(prior), read_json(current)
            if not isinstance(entries, dict) or (later is not MISSING and not isinstance(later, dict)):
                raise CheckpointError("unreadable checkpoint ledger")
            ledger = {str(work / Path(k).relative_to(source)) if Path(k).is_relative_to(source) else k: value
                      for k, value in entries.items()}
            if isinstance(later, dict):
                ledger.update(later)
            if len(ledger) > LEDGER_MAX:
                ledger = dict(sorted(ledger.items(), key=_entry_time, reverse=True)[:LEDGER_MAX])
            atomic_write(current, json.dumps(ledger))
        if tip:
            update = ["-c", f"core.hooksPath={os.devnull}", "update-ref"]
            if not successor:
                self.git.must([*update, new_ref, tip, ""], work)
            self.git.must([*update, "-d", old_ref, tip], work)
        # Keep the old metadata until every other step has succeeded so a retry can find it.
        prior.unlink(missing_ok=True)
        (self.store / INDEXES / old).unlink(missing_ok=True)
        (projects / f"{old}.json").unlink()

    def _checked(self, workdir: Path, commit: str, file: str | None = None) -> Path:
        if not commit or not commit.strip():
            raise CheckpointError("Empty commit hash")
        if commit.startswith("-"):
            raise CheckpointError(f"Invalid commit hash (must not start with '-'): {commit!r}")
        if not _HASH.match(commit):
            raise CheckpointError(f"Invalid commit hash (expected 4-64 hex characters): {commit!r}")
        work = workdir.expanduser().resolve()
        if file is not None:
            _check_file(file, work)
        if not (self.store / "HEAD").exists():
            raise CheckpointError("No checkpoints exist for this directory")
        if not self.git.run(["cat-file", "-t", commit], work).ok:
            raise CheckpointError(f"Checkpoint '{commit}' not found")
        return work

    def _init(self) -> str | None:
        if not self.store.exists():
            self.base.mkdir(parents=True, exist_ok=True)
            _archive_legacy(self.base)
        return self.git.init()

    def _touch(self, work: Path) -> None:
        path = self.store / PROJECTS / f"{project_hash(work)}.json"
        old = read_json(path)
        old = old if isinstance(old, dict) else {}
        now = time.time()
        meta = {**old, "workdir": str(work), "created_at": old.get("created_at", now), "last_touch": now}
        meta.update(_parent_identity(work))  # a failed probe keeps the identity recorded before
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            write_json(path, meta, indent=None)
        except OSError as exc:
            logger.debug("could not write project metadata %s: %s", path, exc)

    def _store_paths(self, work: Path) -> list[str]:
        """The checkpoint base and its lock file, relative to *work* when *work* holds them."""
        try:
            rel = self.base.resolve().relative_to(work)
        except ValueError:
            return []
        return [rel.as_posix(), (rel.parent / f".{rel.name}.lock").as_posix()] if rel.parts else []


def render_list(checkpoints: list[Checkpoint], directory: str) -> str:
    """`main`'s `/rollback` listing (CLI and messaging alike)."""
    if not checkpoints:
        return f"No checkpoints found for {directory}"
    lines = [f"📸 Checkpoints for {directory}:\n"]
    for i, cp in enumerate(checkpoints, 1):
        when = cp.timestamp
        if "T" in when:
            when = f"{when.split('T')[0]} {when.split('T')[1].split('+')[0].split('-')[0][:5]}"
        files = cp.files_changed
        stat = f"  ({files} file{'s' if files != 1 else ''}, +{cp.insertions}/-{cp.deletions})" if files else ""
        label = f"  [{Path(cp.workdir).name or cp.workdir}]" if cp.workdir and directory == "all directories" else ""
        lines.append(f"  {i}. {cp.short_hash}  {when}{label}  {cp.reason}{stat}")
    lines.append("\n  /rollback <N>             restore to checkpoint N")
    lines.append("  /rollback diff <N>        preview changes since checkpoint N")
    lines.append("  /rollback <N> <file>      restore a single file from checkpoint N")
    return "\n".join(lines)


def resolve_ref(checkpoints: list[Checkpoint], ref: str) -> str:
    """A `/rollback` argument as a commit: a list number (1..N, no leading zero) or a hash of 4+
    characters. Raises `CheckpointError` for a short out-of-range number."""
    ref = (ref or "").strip()
    if ref.isdigit() and not ref.startswith("0") and int(ref) <= len(checkpoints):
        return checkpoints[int(ref) - 1].hash
    if ref.isdigit() and len(ref) < 4:
        raise CheckpointError(f"Invalid checkpoint number. Use 1-{len(checkpoints)}.")
    return ref


def _snapshot_time(second: str, body: str) -> tuple[float, bool] | None:
    """Use the trailer written after the reason. Older snapshots have only Git time."""
    for line in reversed(body.splitlines()):
        key, _, value = line.partition(":")
        if key.strip() == TAKEN_AT:
            with contextlib.suppress(ValueError):
                if 0 < (when := float(value)) < float("inf"):
                    return when, True
    return (float(second), False) if second.strip().isdigit() else None


def _sha256(path: Path) -> str | None:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def _entry_time(item: tuple[str, Any]) -> float:
    entry = item[1]
    return float(entry.get("ts", 0) or 0) if isinstance(entry, dict) else 0.0


def _excluding(paths: list[str]) -> list[str]:
    return ["--", *(f":(exclude){p}" for p in paths)] if paths else []


def _gitlinks(ls_tree: str) -> list[str]:
    """Nested repositories (stored as a commit reference, not their files) in `ls-tree -r -z`."""
    return [rec.split("\t", 1)[1] for rec in ls_tree.split("\x00") if rec.startswith("160000 commit ") and "\t" in rec]


def _nested_note(nested: list[str]) -> str:
    more = f" (+{len(nested) - 3})" if len(nested) > 3 else ""
    return f" [nested git repos not captured: {', '.join(nested[:3])}{more}]"


def _blocking(nested: list[str], work: Path, file: str | None) -> list[str]:
    """The nested repositories a restore would have to put back but cannot (no files captured)."""
    if not nested or file is None:
        return nested
    wanted = Path(os.path.normpath(work / file))
    parts = wanted.relative_to(work).parts if wanted.is_relative_to(work) else Path(file).parts
    return [repo for repo in nested if (r := PurePosixPath(repo).parts) and
            (parts[:len(r)] == r or r[:len(parts)] == parts)]


def _check_file(file: str, work: Path) -> None:
    if not file.strip():
        raise CheckpointError("Empty file path")
    if os.path.isabs(file):
        raise CheckpointError(f"File path must be relative, got absolute path: {file!r}")
    if not (work / file).resolve().is_relative_to(work):
        raise CheckpointError(f"File path escapes the working directory via traversal: {file!r}")


def _shortstat(line: str) -> tuple[int, int, int]:
    """(files, insertions, deletions) of a `git diff --shortstat` line."""
    counts = (re.search(rf"(\d+) {word}", line) for word in ("file", "insertion", "deletion"))
    files, insertions, deletions = (int(m.group(1)) if m else 0 for m in counts)
    return files, insertions, deletions


def _parent_identity(work: Path) -> dict[str, int]:
    """`(st_dev, st_ino)` of the project's parent while the project is there: after an unmount
    the same path shows another directory, which orphan pruning must not read as a deletion."""
    try:
        if not work.exists():
            return {}
        st = work.parent.stat()
    except OSError:
        return {}
    return {"workdir_parent_dev": st.st_dev, "workdir_parent_ino": st.st_ino} if st.st_dev and st.st_ino else {}


def _file_count(root: Path) -> int:
    """Files a snapshot would stage (the default excludes pruned), stopping past `MAX_FILES`."""
    from fnmatch import fnmatchcase

    from hermes.agent.checkpoints.shadow_git import DEFAULT_EXCLUDES

    dirs = tuple(p[:-1] for p in DEFAULT_EXCLUDES if p.endswith("/"))
    files = tuple(p for p in DEFAULT_EXCLUDES if not p.endswith("/"))
    count = 0
    for current, subdirs, names in os.walk(root, followlinks=False):
        kept = []
        for name in subdirs:
            if (Path(current) / name).is_symlink():
                count += not any(fnmatchcase(name, p) for p in files)
            elif not any(fnmatchcase(name, p) for p in dirs + files):  # git applies `*.log` to directories too
                kept.append(name)
        subdirs[:] = kept
        count += sum(1 for name in names if not any(fnmatchcase(name, p) for p in files))
        if count > MAX_FILES:
            break
    return count


def _archive_legacy(base: Path) -> None:
    """Move what an older layout left directly under the base (one shadow repo per project) into
    `legacy-<time>/`, kept for `hermes checkpoints clear-legacy`."""
    legacy: Path | None = None
    for child in sorted(base.iterdir()):
        if child.name in (STORE, PRUNE_MARKER) or child.name.startswith(LEGACY_PREFIX):
            continue
        if legacy is None:
            legacy = base / f"{LEGACY_PREFIX}{time.strftime('%Y%m%d-%H%M%S')}"
            legacy.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(child), str(legacy / child.name))
        except OSError as exc:
            logger.warning("Could not archive legacy checkpoint %s: %s", child, exc)
