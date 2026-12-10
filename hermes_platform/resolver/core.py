"""Result types shared by the resolvers, and `locate_command`: `hermes_core.platform.which` plus the
directories tools install to outside PATH, every candidate recorded in the order it was tried.

Location reads file metadata only: it never opens a file, spawns, or connects.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Generic, Literal, TypeVar

from hermes_core import paths
from hermes_core.platform import Search, find, is_executable_file, which

Kind = Literal["explicit_path", "path_executable", "known_path", "package_runner", "missing"]

T = TypeVar("T")


class _Absent:
    __slots__ = ()

    def __repr__(self) -> str:
        return "ABSENT"


ABSENT = _Absent()


class CheckState(Enum):
    NOT_CHECKED = "not_checked"
    PRESENT = "present"
    ABSENT = "absent"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


@dataclass(frozen=True)
class Observation(Generic[T]):
    """One checked fact. Consumers branch on `state`; `detail` is never parsed."""

    state: CheckState
    value: T | None = None
    detail: str = ""

    @classmethod
    def not_checked(cls) -> Observation[T]:
        return cls(CheckState.NOT_CHECKED)


@dataclass(frozen=True)
class Candidate:
    value: str
    source: str
    present: bool


@dataclass(frozen=True)
class LookupContext:
    """`path`: ABSENT or None = this process's PATH, "" = search nothing. `pathext`: None = this
    process's PATHEXT."""

    path: str | None | _Absent = ABSENT
    pathext: str | None = None

    def search(self) -> Search:
        """This process's search with the context's overrides applied."""
        overrides = {key: value for key, value in (("PATH", self.path), ("PATHEXT", self.pathext))
                     if isinstance(value, str)}
        return Search.for_child({**os.environ, **overrides} if overrides else None)


@dataclass(frozen=True)
class Resolution:
    kind: Kind
    candidates: tuple[Candidate, ...] = ()

    @property
    def command(self) -> tuple[str, ...]:
        first = next((c for c in self.candidates if c.present), None)
        return (first.value,) if first else ()

    @property
    def source(self) -> str:
        first = next((c for c in self.candidates if c.present), None)
        return first.source if first else "none"

    @property
    def present(self) -> tuple[Candidate, ...]:
        return tuple(c for c in self.candidates if c.present)

    @property
    def found(self) -> bool:
        return self.kind != "missing"


def expand(path: str) -> str:
    """`~` and `$VAR`/`%VAR%` in a declared location, from this process's environment."""
    return paths.expand_vars(paths.expand_user(path, os.environ), os.environ)


def locate_command(name: str, ctx: LookupContext | None = None, *, known_dirs: tuple[str, ...] = ()) -> Resolution:
    """Find `name` on PATH, then in `known_dirs`, recording every candidate in probe order. A name
    with a directory part is an explicit path: present only when absolute and executable."""
    name = name.strip()
    if os.sep in name or (os.altsep and os.altsep in name):
        expanded = expand(name)
        present = os.path.isabs(expanded) and is_executable_file(expanded)
        return Resolution("explicit_path" if present else "missing", (Candidate(expanded, "explicit", present),))
    search = (ctx or LookupContext()).search()
    hit = which(name, search)
    candidates = [Candidate(hit or name, "PATH", hit is not None)]
    for d in known_dirs:
        base = expand(d)
        # No cwd: a known dir whose variable did not expand is relative and names nothing.
        found = find(name, Search((base,), search.exts, search.nt), None, is_executable_file)
        candidates.append(Candidate(found or os.path.join(base, name), f"known_dir:{d}", found is not None))
    kind: Kind = next(("path_executable" if c.source == "PATH" else "known_path" for c in candidates if c.present),
                      "missing")
    return Resolution(kind, tuple(candidates))
