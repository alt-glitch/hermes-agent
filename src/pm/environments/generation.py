"""`Family` and `Generation`: the one shape for every environment pm builds and switches.

A family is a directory of immutable generations plus one selection record:

    <root>/.lock              the family lock (`Lease`): a builder holds it from first byte to
                              selection; `collect` holds it while it removes
    <root>/selected.json      {"generation", "token", "retired": {id: unix time}}
    <root>/<id>/              a generation; complete once <id>/manifest.json exists
    <root>/leases/<id>.lock   a shared kernel lock per running user of <id>

The app venv, the test environment and every side environment are families; one collector
(`collect`) serves them all (formal `GenerationGcNew`): a generation goes when the selection does
not name it, no lease is held on it, and the selection moved off it longer ago than the grace (a
reader reads the selection, leases what it read, and re-reads, so the grace only has to cover
that step). A generation that was never selected goes at once: only the builder, who holds the
family lock that `collect` also takes, could be writing it. Kills at any point leave the
selection on a whole generation.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final, NamedTuple

from pm.disk.fs import (
    Corrupt,
    KernelLock,
    LockBusy,
    Missing,
    empty_trash,
    lock_is_held,
    open_lock,
    read_state,
    remove_tree,
    sync_tree,
    write_json,
)
from pm.disk.lease import Lease, acquire

GRACE_SECONDS: Final = 3600.0
_RESERVED: Final = frozenset({"leases", "selected.json", ".lock", "active.json"})


class Selection(NamedTuple):
    generation: str | None
    token: int = 0
    retired: Mapping[str, float] = {}  # never mutated: every change builds a new Selection

    @classmethod
    def parse(cls, value: Any) -> Selection:
        generation = value.get("generation")
        if generation is not None and (not isinstance(generation, str) or not _valid_id(generation)):
            raise ValueError(f"bad generation id {generation!r}")
        token = value.get("token", 0)
        retired = value.get("retired", {})
        if not isinstance(token, int) or not isinstance(retired, dict):
            raise ValueError("token is an integer and retired an object")
        return cls(generation, token, {str(k): float(v) for k, v in retired.items() if _valid_id(str(k))})

    def to_json(self) -> dict[str, Any]:
        return {"generation": self.generation, "token": self.token, "retired": dict(sorted(self.retired.items()))}


def _valid_id(name: str) -> bool:
    return bool(name) and "/" not in name and "\\" not in name and name not in (".", "..") \
        and not name.startswith(".") and name not in _RESERVED


class Generation(NamedTuple):
    family: Path
    id: str
    manifest: Mapping[str, Any]

    @property
    def path(self) -> Path:
        return self.family / self.id

    @property
    def venv(self) -> Path:
        return self.path / "venv"

    @property
    def python(self) -> Path:
        return venv_python(self.venv)


def venv_python(venv: Path) -> Path:
    return venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python"


class CollectReport(NamedTuple):
    removed: tuple[str, ...] = ()
    leased: tuple[str, ...] = ()
    busy: bool = False


class Family:
    def __init__(self, root: Path) -> None:
        self.root = root

    # --- reading ---------------------------------------------------------------------------

    def selection(self) -> Selection:
        """The selection; a missing or unreadable record selects nothing (the next build writes
        a good one; nothing is guessed from directory contents)."""
        found = read_state(self.root / "selected.json", Selection.parse)
        return found if isinstance(found, Selection) else Selection(None)

    def generation(self, gen_id: str) -> Generation | None:
        manifest = read_state(self.root / gen_id / "manifest.json", _parse_manifest)
        if isinstance(manifest, (Missing, Corrupt)):
            return None
        return Generation(self.root, gen_id, manifest)

    def selected(self) -> Generation | None:
        chosen = self.selection().generation
        return None if chosen is None else self.generation(chosen)

    # --- using -----------------------------------------------------------------------------

    def lease(self, gen_id: str) -> KernelLock:
        """A shared lock that keeps *gen_id* from being collected while it is held."""
        return open_lock(self.root / "leases" / f"{gen_id}.lock", shared=True)

    def boot(self) -> tuple[Generation, KernelLock] | None:
        """Read the selection, lease it, and re-read until the two agree."""
        for _ in range(20):
            chosen = self.selected()
            if chosen is None:
                return None
            hold = self.lease(chosen.id)
            if self.selection().generation == chosen.id and self.generation(chosen.id) is not None:
                return chosen, hold
            hold.release()
        return None

    # --- building --------------------------------------------------------------------------

    def acquire(self, *, timeout: float | None = None, on_wait=None) -> Lease:
        self.root.mkdir(parents=True, exist_ok=True)
        lease = acquire(self.root / ".lock", timeout=timeout, on_wait=on_wait)
        try:
            self._take_over_main(lease)
        except BaseException:
            lease.release()
            raise
        return lease

    def _take_over_main(self, lease: Lease) -> None:
        """A root `main` built (`active.json` + `gen-*`) becomes this family in one step: every
        generation in it is retired now (its readers hold no lease, so the grace protects them)
        and `main`'s pointer goes."""
        legacy = self.root / "active.json"
        if not legacy.exists():
            return
        self.retire_all(lease, [child.name for child in self.root.iterdir() if child.is_dir()])
        legacy.unlink()

    def begin(self, lease: Lease) -> Path:
        lease.fence()
        gen_id = f"{time.strftime('%Y%m%d%H%M%S', time.gmtime())}-{uuid.uuid4().hex[:8]}"
        path = self.root / gen_id
        path.mkdir(parents=True)
        return path

    def commit(self, lease: Lease, path: Path, manifest: Mapping[str, Any]) -> Generation:
        """Seal *path* as a generation and select it: flush the tree, write its manifest, then
        (fenced on the lease) point the selection at it."""
        sync_tree(path)
        write_json(path / "manifest.json", dict(manifest))
        lease.fence()
        previous = self.selection()
        retired = dict(previous.retired)
        if previous.generation is not None and previous.generation != path.name:
            retired[previous.generation] = time.time()
        retired.pop(path.name, None)
        write_json(self.root / "selected.json", Selection(path.name, lease.token, retired).to_json())
        return Generation(self.root, path.name, dict(manifest))

    def retire_all(self, lease: Lease, names: list[str]) -> None:
        """Mark directories as superseded now, so `collect` honours the grace for them (used when
        taking over a root `main` built, whose readers are not leased)."""
        lease.fence()
        previous = self.selection()
        retired = {**previous.retired, **{name: time.time() for name in names if _valid_id(name)}}
        write_json(self.root / "selected.json", Selection(previous.generation, lease.token, retired).to_json())

    # --- collecting ------------------------------------------------------------------------

    def collect(self, *, grace: float = GRACE_SECONDS, now: float | None = None,
                timeout: float = 30.0) -> CollectReport:
        """Remove what nothing uses. A root `main` still points into (`active.json`) is left to
        `main`: it is taken over by the next build here, never by a gc pass."""
        if (self.root / "active.json").exists():
            return CollectReport(busy=True)
        try:
            lease = acquire(self.root / ".lock", timeout=timeout)
        except LockBusy:
            return CollectReport(busy=True)
        except FileNotFoundError:
            return CollectReport()
        with lease:
            return self._collect_locked(lease, grace, time.time() if now is None else now)

    def _collect_locked(self, lease: Lease, grace: float, now: float) -> CollectReport:
        if isinstance(read_state(self.root / "selected.json", Selection.parse), Corrupt):
            return CollectReport(busy=True)  # never judge "unselected" from a record we cannot read
        selection = self.selection()
        removed, leased = [], []
        try:
            children = sorted(self.root.iterdir())
        except FileNotFoundError:
            return CollectReport()
        for child in children:
            name = child.name
            if not _valid_id(name) or not child.is_dir() or name == selection.generation:
                continue
            if lock_is_held(self.root / "leases" / f"{name}.lock"):
                leased.append(name)
                continue
            retired_at = selection.retired.get(name)
            if retired_at is not None and 0 <= now - retired_at < grace:
                continue
            if remove_tree(child):
                removed.append(name)
            (self.root / "leases" / f"{name}.lock").unlink(missing_ok=True)
        gone = {name for name in selection.retired if not (self.root / name).exists()}
        if gone:
            lease.fence()
            kept = {k: v for k, v in selection.retired.items() if k not in gone}
            write_json(self.root / "selected.json", Selection(selection.generation, lease.token, kept).to_json())
        self._drop_stale_leases(selection)
        empty_trash(self.root)
        return CollectReport(tuple(removed), tuple(leased))

    def _drop_stale_leases(self, selection: Selection) -> None:
        leases = self.root / "leases"
        try:
            files = list(leases.iterdir())
        except FileNotFoundError:
            return
        for lease_file in files:
            name = lease_file.name.removesuffix(".lock")
            if not (self.root / name).exists() and not lock_is_held(lease_file):
                lease_file.unlink(missing_ok=True)


def _parse_manifest(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not isinstance(value.get("inputs"), str):
        raise ValueError("a manifest names its inputs")
    return value
