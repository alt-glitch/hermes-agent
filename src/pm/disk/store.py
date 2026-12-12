"""The tool store: immutable entries, one record file, one lock.

    <store>/<entry>/            a published tool tree (never edited; replaced only by a new name)
    <store>/store.json          {"schema": 2, "entries": {entry: {package, version, target,
                                 artifacts, digest, users}}}
    <store>/.lock               the store lock (`Lease`), held for every change
    <store>/.downloads/<sha256> verified downloads (`.part` while incomplete)
    <store>/.staging-*, .trash-* scratch of a running or killed installer

An entry is published by renaming a complete staged tree to its free name and then recording it;
a directory under the store that `store.json` does not record is never trusted (a killed publish
leaves one; the next publish or `pm gc` removes it). `users` lists the install state dirs that
reference an entry; an install records itself before its own state names the entry, so `collect`
never removes an entry a live install could reach (PM-03).
"""

import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from pm.artifacts.lockfile import Pin
from pm.artifacts.packages import Package, Unpack
from pm.artifacts.target import Target
from pm.disk.fs import (
    Corrupt,
    Missing,
    atomic_write,
    dump_json,
    empty_trash,
    lock_is_held,
    publish_tree,
    read_state,
    remove_tree,
    scratch_name,
    tree_digest,
)
from pm.disk.lease import Lease, LeaseRecord, acquire
from pm.errors import InstallError

if TYPE_CHECKING:
    from pm.artifacts.download import Progress

SCHEMA: Final = 2


@dataclass(frozen=True, slots=True)
class EntryRecord:
    name: str
    package: str
    version: str
    target: str
    artifacts: tuple[str, ...]
    digest: str
    users: frozenset[str] = frozenset()

    @classmethod
    def parse(cls, name: str, value: Any) -> EntryRecord:
        artifacts = value["artifacts"]
        users = value.get("users", [])
        if not isinstance(artifacts, list) or not all(isinstance(a, str) for a in artifacts):
            raise ValueError(f"{name}: artifacts is a list of strings")
        if not isinstance(users, list) or not all(isinstance(u, str) for u in users):
            raise ValueError(f"{name}: users is a list of strings")
        fields = [value[k] for k in ("package", "version", "target", "digest")]
        if not all(isinstance(f, str) for f in fields):
            raise ValueError(f"{name}: package, version, target and digest are strings")
        return cls(name, *fields[:3], tuple(artifacts), fields[3], frozenset(users))

    def to_json(self) -> dict[str, Any]:
        return {"artifacts": list(self.artifacts), "digest": self.digest, "package": self.package,
                "target": self.target, "users": sorted(self.users), "version": self.version}

    def matches(self, pin: Pin, target: Target) -> bool:
        return (self.package, self.version, self.target, self.artifacts) == (
            pin.name, pin.version, target.value, pin.identity(target))


@dataclass(frozen=True, slots=True)
class StoreState:
    entries: Mapping[str, EntryRecord] = field(default_factory=dict)

    @classmethod
    def parse(cls, value: Any) -> StoreState:
        if value.get("schema") != SCHEMA or not isinstance(value.get("entries"), dict):
            raise ValueError(f"not a schema {SCHEMA} store record")
        return cls({name: EntryRecord.parse(name, row) for name, row in value["entries"].items()
                    if _entry_name_ok(name)})

    def to_bytes(self) -> bytes:
        return dump_json({"entries": {n: e.to_json() for n, e in sorted(self.entries.items())}, "schema": SCHEMA})

    def find(self, pin: Pin, target: Target) -> EntryRecord | None:
        return next((e for e in self.entries.values() if e.matches(pin, target)), None)

    def with_entry(self, entry: EntryRecord) -> StoreState:
        return StoreState({**self.entries, entry.name: entry})


def _entry_name_ok(name: str) -> bool:
    return bool(name) and "/" not in name and "\\" not in name and not name.startswith(".") and name != "store.json"


@dataclass(frozen=True, slots=True)
class StoreReport:
    removed: tuple[str, ...] = ()
    kept: int = 0


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root

    @property
    def record_path(self) -> Path:
        return self.root / "store.json"

    def read(self) -> StoreState:
        """The recorded entries. A missing record is an empty store; an unreadable one raises:
        guessing "empty" would let `collect` delete every tool."""
        found = read_state(self.record_path, StoreState.parse)
        if isinstance(found, Missing):
            return StoreState()
        if isinstance(found, Corrupt):
            raise InstallError("store", f"{self.record_path} is unreadable ({found.reason})",
                               "move it aside and run `hermes pm install`")
        return found

    def lock(self, *, on_wait: Callable[[LeaseRecord | None], None] | None = None) -> Lease:
        return acquire(self.root / ".lock", on_wait=on_wait)

    def write(self, lease: Lease, state: StoreState) -> None:
        lease.fence()
        data = state.to_bytes()
        if not self.record_path.exists() or self.record_path.read_bytes() != data:
            atomic_write(self.record_path, data)

    def path(self, entry: str) -> Path:
        return self.root / entry

    # --- install ---------------------------------------------------------------------------

    def ensure(self, lease: Lease, package: Package, pin: Pin, target: Target, user: str, *,
               mirror_file: Path, progress: Progress | None = None) -> EntryRecord:
        """The recorded entry for *pin* on *target*, published if missing, with *user* recorded
        as one of its users. Holds the store lease throughout (the caller took it)."""
        state = self.read()
        # A damaged tree may still be in use by another installation. Leave it in
        # place, reusing a verified repair if a previous run already published one.
        for found in state.entries.values():
            if not found.matches(pin, target) or not self.usable(found, package, target):
                continue
            if user not in found.users:
                found = replace(found, users=found.users | {user})
                self.write(lease, state.with_entry(found))
            return found
        artifacts = pin.for_target(target)
        if not artifacts:
            raise InstallError(package.name, f"not available on {target.value}")
        files = self._download(package, artifacts, mirror_file, progress)
        staged = self._stage(package, pin, target, files)
        name = self._free_name(state, package.entry_name(pin.version, target), pin, target)
        try:
            digest = tree_digest(staged)
            publish_tree(staged, self.path(name))
        except BaseException:
            remove_tree(staged)
            raise
        entry = EntryRecord(name, pin.name, pin.version, target.value, pin.identity(target), digest,
                            frozenset({user}))
        self.write(lease, self.read().with_entry(entry))
        return entry

    def _download(self, package: Package, artifacts: Iterable[Any], mirror_file: Path,
                  progress: Progress | None) -> list[Path]:
        from pm.artifacts.download import DownloadError, fetch, mirror_url

        files = []
        for artifact in artifacts:
            if artifact.sha256 is None:
                raise InstallError(package.name, f"{artifact.url} is not a download pm installs")
            try:
                downloaded = fetch(artifact.url, artifact.sha256, self.root / ".downloads",
                                   mirror=mirror_url(artifact.sha256, mirror_file), progress=progress)
            except DownloadError as error:
                raise InstallError(package.name, f"download failed: {error}",
                                   "check the network or proxy settings and run `hermes pm install` again") from None
            files.append(downloaded)
        return files

    def _stage(self, package: Package, pin: Pin, target: Target, files: list[Path]) -> Path:
        from pm.artifacts.archive import UnpackError, unpack

        staged = self.root / scratch_name("staging")
        inputs = staged / ".inputs"
        inputs.mkdir(parents=True)
        try:
            for index, (artifact, file) in enumerate(zip(pin.for_target(target) or (), files, strict=True)):
                # The unpackers go by the upstream file name; a download is kept under its digest.
                named = _link(file, inputs / f"{index}-{artifact.filename}")
                unpack(named, package.step(artifact.url, index), staged, target)
            remove_tree(inputs)
            _finish(package, staged, target)
            problem = check_entry(package, staged, target)
            if problem:
                raise InstallError(package.name, problem)
        except UnpackError as error:
            remove_tree(staged)
            raise InstallError(package.name, f"unpack failed: {error}") from None
        except BaseException:
            remove_tree(staged)
            raise
        return staged

    def _free_name(self, state: StoreState, preferred: str, pin: Pin, target: Target) -> str:
        """The entry name to publish under. A directory under the preferred name that nothing
        records is a killed publish: it goes. One recorded for another pin keeps its name, and the
        new entry takes a suffixed one."""
        candidate = preferred
        for attempt in range(100):
            path = self.path(candidate)
            recorded = state.entries.get(candidate)
            if recorded is None:
                if path.exists() or path.is_symlink():
                    remove_tree(path)
                return candidate
            if not path.exists():
                return candidate  # recorded but gone: publishing replaces the record
            candidate = f"{preferred}-{pin.identity(target)[0][:8]}" if attempt == 0 else f"{preferred}-{attempt}"
        raise InstallError(pin.name, f"no free store entry name for {preferred}")

    # --- verify ----------------------------------------------------------------------------

    def usable(self, entry: EntryRecord, package: Package, target: Target) -> bool:
        """An explicit install can reuse only an intact, complete tool."""
        try:
            return not self.verify(entry) and not check_entry(package, self.path(entry.name), target)
        except OSError:
            return False

    def verify(self, entry: EntryRecord) -> str:
        """'' when the entry's bytes hash to the recorded digest, else what is wrong."""
        path = self.path(entry.name)
        if path.is_symlink() or not path.is_dir():
            return f"{path} is missing"
        return "" if tree_digest(path) == entry.digest else "realized bytes do not match recorded digest"

    # --- collect ---------------------------------------------------------------------------

    def collect(self, lease: Lease, live: Callable[[EntryRecord], frozenset[str]]) -> StoreReport:
        """Remove every entry no live user references, every unrecorded directory, scratch left
        by killed installers, and downloads no installer holds. *live* returns the users of an
        entry that still reference it."""
        state = self.read()
        kept: dict[str, EntryRecord] = {}
        for name, entry in state.entries.items():
            users = live(entry)
            if users and self.path(name).is_dir():
                kept[name] = replace(entry, users=users)
        # The record drops an entry before its tree goes: a kill in between leaves an unrecorded
        # directory (removed below, now or next time), never a record naming a missing tree.
        self.write(lease, StoreState(kept))
        removed: list[str] = []
        for child in sorted(self.root.iterdir()) if self.root.is_dir() else ():
            if child.name.startswith(".") or child.name in kept or child.name == "store.json":
                continue
            if child.is_dir() or child.is_symlink():
                remove_tree(child)
                removed.append(child.name)
        empty_trash(self.root)
        removed.extend(self._collect_downloads())
        return StoreReport(tuple(removed), len(kept))

    def _collect_downloads(self) -> list[str]:
        downloads = self.root / ".downloads"
        removed = []
        for child in sorted(downloads.iterdir()) if downloads.is_dir() else ():
            if child.suffix == ".lock":
                continue
            sha = child.name.split(".", 1)[0]
            if lock_is_held(downloads / f"{sha}.lock"):
                continue
            child.unlink(missing_ok=True) if child.is_file() else remove_tree(child)
            (downloads / f"{sha}.lock").unlink(missing_ok=True)
            removed.append(f".downloads/{child.name}")
        return removed


def _link(source: Path, named: Path) -> Path:
    try:
        os.link(source, named)
    except OSError:
        import shutil

        shutil.copyfile(source, named)
    return named


def _finish(package: Package, staged: Path, target: Target) -> None:
    if package.marker:
        (staged / package.marker).write_bytes(b"")
    if package.name == "npm":
        _npm_shims(staged, target)


def _npm_shims(staged: Path, target: Target) -> None:
    """npm's own `bin` entries, as its global install would write them."""
    if target.windows:
        for name in ("npm", "npx"):
            (staged / f"{name}.cmd").write_text(
                f'@node "%~dp0\\lib\\node_modules\\npm\\bin\\{name}-cli.js" %*\r\n', encoding="utf-8")
        return
    bindir = staged / "bin"
    bindir.mkdir(exist_ok=True)
    for name in ("npm", "npx"):
        link = bindir / name
        if target.libc == "bionic":
            link.write_text('#!/data/data/com.termux/files/usr/bin/sh\nhere="$(cd "$(dirname "$0")" && pwd)"\n'
                            f'exec node "$here/../lib/node_modules/npm/bin/{name}-cli.js" "$@"\n', encoding="utf-8")
            link.chmod(0o755)
        else:
            link.symlink_to(f"../lib/node_modules/npm/bin/{name}-cli.js")


def check_entry(package: Package, entry: Path, target: Target) -> str:
    """'' when a tree has what this package needs on *target* (its binary, its marker)."""
    if package.marker and not (entry / package.marker).is_file():
        return f"{package.marker} missing under {entry}"
    relative = package.binary_path(target)
    if relative is not None and not (entry / relative).exists():
        return f"{relative} missing under {entry}"
    return ""


def unpackable(package: Package, pin: Pin, target: Target) -> bool:
    """Whether pm itself can install *pin* on *target* (a docker image is not a download)."""
    artifacts = pin.for_target(target)
    return bool(artifacts) and all(package.step(a.url, i).unpack is not Unpack.EXTERNAL
                                   for i, a in enumerate(artifacts))
