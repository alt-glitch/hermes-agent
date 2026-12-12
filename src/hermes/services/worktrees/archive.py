"""An archive stores disk bytes as a tree, with HEAD and a snapshot of the index as its parents."""

import io
import json
import math
import os
import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from hermes.services.worktrees.git import Git

_PREFIX = "refs/hermes/archive/"


@dataclass(frozen=True, slots=True)
class Archive:
    ref: str
    name: str
    sha: str
    created: float
    meta: dict[str, object]
    staged: str = ""

    @property
    def branch(self) -> str:
        return str(self.meta.get("branch") or "")

    @property
    def skipped(self) -> Iterator[tuple[str, int]]:
        files = self.meta.get("skipped_untracked")
        if isinstance(files, list):
            for item in files:
                if isinstance(item, dict) and isinstance(item.get("bytes"), int):
                    yield str(item.get("path")), item["bytes"]


@dataclass(frozen=True, slots=True)
class Restored:
    archive: Archive
    path: Path
    head: str
    detached: bool


def archives(repo: Git) -> list[Archive]:
    fields = "--format=%(refname)%00%(objectname)%00%(creatordate:unix)%00%(contents:body)%00"
    rows = repo.text("for-each-ref", "--sort=-creatordate", fields, _PREFIX)
    found = []
    for row in rows.rstrip("\0").split("\0\n") if rows else ():
        ref, sha, stamp, body = row.split("\0", 3)
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = {}
        meta = parsed if isinstance(parsed, dict) else {}
        created = meta.get("created")
        if not isinstance(created, (int, float)) or not math.isfinite(created):
            created = float(stamp or 0)
        found.append(Archive(ref, ref.removeprefix(_PREFIX), sha, float(created), meta))
    return found


def _component(name: str) -> str:
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
    return re.sub(r"\.{2,}", "-", text).removesuffix(".lock") or "tree"


def _find(repo: Git, name: str) -> Archive:
    found = archives(repo)
    for entry in found:
        if name in (entry.ref, entry.name):
            return entry
    for entry in found:
        if entry.meta.get("name") == name or entry.name == _component(name):
            return entry
    raise ValueError(f"no archive named {name}")


def _files(repo: Git, sha: str) -> Iterator[tuple[Path, str, bytes]]:
    """Read raw blobs in bounded batches. No checkout filters or newline conversion."""
    paths = repo.run("ls-tree", "-rzl", sha)
    pending: list[tuple[Path, str, bytes, int]] = []
    size = 0
    for record in paths.split(b"\0"):
        if record:
            details, name = record.split(b"\t", 1)
            mode, kind, oid, count = details.split()
            path = Path(os.fsdecode(name))
            if (kind != b"blob" or mode not in (b"100644", b"100755", b"120000") or path.anchor or
                    any(p in ("", ".", "..") or p.casefold() == ".git" for p in path.parts)):
                raise ValueError(f"unsafe path or unsupported file in archive: {path}")
            pending.append((path, mode.decode(), oid, int(count)))
            size += int(count)
            if len(pending) < 1000 and size < 8 * 1024 * 1024:
                continue
        if pending:
            body = io.BytesIO(repo.run("cat-file", "--batch", data=b"".join(item[2] + b"\n" for item in pending)))
            for relative, bits, key, length in pending:
                if body.readline() != key + b" blob " + str(length).encode() + b"\n":
                    raise ValueError("archive blob missing")
                yield relative, bits, body.read(length)
                if body.read(1) != b"\n":
                    raise ValueError("archive blob truncated")
            pending.clear()
            size = 0


def _extract(repo: Git, sha: str, folder: Path) -> None:
    links = []
    for path, mode, data in _files(repo, sha):
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if mode == "120000":
            links.append((target, os.fsdecode(data)))
        else:
            with target.open("xb") as file:
                file.write(data)
            if mode == "100755":
                target.chmod(target.stat().st_mode | 0o111)
    for target, link in links:
        target.symlink_to(link)


def _destination(repo: Git, entry: Archive, folder: str | None) -> Path:
    if folder:
        path = Path(folder).expanduser().absolute()
    else:
        # An imported archive must never choose an arbitrary absolute path on this machine.
        root = repo.path / ".worktrees"
        name = str(entry.meta.get("name") or entry.name)
        path = root / name
        if root.is_symlink() or path.parent != root or path.name in (".", ".."):
            raise ValueError("unsafe original worktree path; pass --path")
    if ".git" in path.resolve().parts:
        raise ValueError("cannot restore inside a Git administration directory")
    if path.is_symlink() or (path.exists() and (not path.is_dir() or any(path.iterdir()))):
        raise ValueError(f"{path} already exists; pass a different path")
    return path


def restore(repo: Git, name: str, folder: str | None) -> Restored:
    entry = _find(repo, name)
    path = _destination(repo, entry, folder)
    head = repo.text("rev-parse", "--verify", f"{entry.sha}^1")
    index = repo.text("rev-parse", "--verify", f"{entry.sha}^2")
    if entry.meta.get("head", head) != head or entry.meta.get("index_commit", index) != index:
        raise ValueError("archive metadata disagrees with the commit parents")
    branch = entry.branch
    args = ["--detach", str(path), head]
    if branch:
        if branch.startswith("-"):
            raise ValueError("invalid archive branch")
        repo.run("check-ref-format", f"refs/heads/{branch}")
        tip = repo.refs("refs/heads/").get(branch)
        if tip is None:
            args = ["-b", branch, str(path), head]
        elif tip == head and all(c.branch != branch for c in repo.checkouts()):
            args = [str(path), branch]
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as scratch:
        source = Path(scratch)
        _extract(repo, entry.sha, source)
        repo.run("worktree", "add", "--no-checkout", *args)
        target = repo.at(path)
        if target.text("rev-parse", "--verify", "HEAD") != head:
            raise ValueError(f"branch moved during restore; archive retained at {entry.ref}")
        target.run("read-tree", f"{index}^{{tree}}")
        for child in source.iterdir():
            child.rename(path / child.name)
    return Restored(entry, path, head, args[0] == "--detach")
