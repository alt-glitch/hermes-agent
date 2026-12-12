"""Create a restorable archive without changing the checkout, its branch, or the real index."""

import hashlib
import itertools
import json
import os
import stat
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from hermes.services.worktrees.archive import _PREFIX, _component
from hermes.services.worktrees.git import Checkout, Git, GitError

_IDENTITY = {
    f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER")
    for key, value in (("NAME", "Hermes worktree archive"), ("EMAIL", "hermes-archive@localhost"))
}


@dataclass(frozen=True, slots=True)
class Contents:
    index: bytes
    files: dict[str, os.stat_result]
    fingerprint: str


def contents(git: Git) -> Contents:
    index = git.run("ls-files", "--stage", "-z")
    digest = hashlib.sha256(index)
    files = {}
    entries = git.text("ls-files", "--cached", "--others", "--exclude-standard", "-z").split("\0")
    for name in sorted(entries):
        if not name:
            continue
        if name.endswith("/"):
            raise ValueError("cannot archive an embedded repository")
        path = git.path / name
        if any(folder.is_symlink() for folder in path.parents if folder.is_relative_to(git.path)):
            raise ValueError("checkout contains an indirect path")
        try:
            info = path.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue  # Deleted in the working tree, retained in the archive's index parent.
        if not stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode):
            raise ValueError(f"cannot archive special file {name}")
        files[name] = info
        digest.update(os.fsencode(name) + b"\0")
        digest.update(str((info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)).encode())
    return Contents(index, files, digest.hexdigest())


def _records(git: Git, state: Contents) -> Iterator[bytes]:
    """Hash the actual bytes, including symlink targets, bypassing clean and EOL conversion."""
    regular = []
    for name, info in state.files.items():
        if stat.S_ISLNK(info.st_mode):
            data = os.fsencode(os.readlink(git.path / name))
            key = git.run("hash-object", "-w", "--stdin", data=data).strip()
            yield b"120000 " + key + b"\t" + os.fsencode(name) + b"\0"
        else:
            regular.append(name)
    for group in itertools.batched(regular, 64, strict=False):
        keys = git.run("hash-object", "-w", "--no-filters", "--", *group).splitlines()
        for name, key in zip(group, keys, strict=True):
            mode = b"100755" if state.files[name].st_mode & stat.S_IXUSR else b"100644"
            yield mode + b" " + key + b"\t" + os.fsencode(name) + b"\0"


def _tree(git: Git, index: Path, records: bytes) -> str:
    temporary = replace(git, env={**git.env, "GIT_INDEX_FILE": str(index)})
    temporary.run("read-tree", "--empty")
    temporary.run("update-index", "-z", "--index-info", data=records)
    return temporary.text("write-tree")


def _publish(repo: Git, name: str, sha: str) -> str:
    base = _PREFIX + _component(name)
    stamped = base + time.strftime("--%Y%m%dT%H%M%S")
    for ref in (base, stamped, *(f"{stamped}-{i}" for i in range(2, 50))):
        try:
            repo.run("update-ref", "-m", "hermes worktree archive", ref, sha, "")
            return ref
        except GitError:
            if ref.removeprefix(_PREFIX) not in repo.refs(_PREFIX):
                raise
    raise ValueError(f"could not allocate an archive ref for {name}")


def save(repo: Git, entry: Checkout, state: Contents, reason: str) -> str:
    git = Git(entry.path, {**repo.env, **_IDENTITY})
    name = entry.path.name
    with tempfile.TemporaryDirectory() as scratch:
        index = _tree(git, Path(scratch) / "index", state.index)
        disk = _tree(git, Path(scratch) / "disk", b"".join(_records(git, state)))
    staged = git.text("commit-tree", index, "-p", entry.head, "-m", f"index of {name}")
    metadata = dict(version=1, name=name, path=str(entry.path), repo_root=str(repo.path),
                    branch=entry.branch or None, head=entry.head, index_commit=staged,
                    created=int(time.time()), reason=reason, skipped_untracked=[])
    message = f"hermes worktree archive: {name}\n\n{json.dumps(metadata, indent=1)}\n"
    commit = git.text("commit-tree", disk, "-p", entry.head, "-p", staged, data=os.fsencode(message))
    return _publish(repo, name, commit)
