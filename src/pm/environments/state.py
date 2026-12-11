"""One checkout's install state: which store entries it uses and what the user asked for.

    <root>/installs/<key>/state.json    {"schema": 2, "checkout", "tools": {name: entry},
                                         "declined": [...], "extras": {"added": [...],
                                         "removed": [...]}}
    <root>/installs/<key>/install.lock  the install lock (`Lease`): every change to this dir

The extras record is the user's intent, nothing else (PM-13): `--extra X` adds X, `--without X`
removes it, and every sync computes its selection as a function of that intent and what the
checkout declares, never from what an environment happens to contain. Names are compared in PEP
503 normal form everywhere (PM-10).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final

from pm.errors import InstallError
from pm.disk.fs import Corrupt, Missing, dump_json, read_state, write_if_changed
from pm.disk.lease import Lease, acquire

SCHEMA: Final = 2


def normalize(name: str) -> str:
    """PEP 503: the one spelling of a distribution or extra name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _names(value: Any) -> frozenset[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError("expected a list of names")
    return frozenset(normalize(v) for v in value)


@dataclass(frozen=True, slots=True)
class InstallState:
    checkout: str = ""
    tools: Mapping[str, str] = field(default_factory=dict)
    declined: frozenset[str] = frozenset()  # optional default packages the user left out
    extras_added: frozenset[str] = frozenset()
    extras_removed: frozenset[str] = frozenset()

    @classmethod
    def parse(cls, value: Any) -> InstallState:
        if value.get("schema") != SCHEMA:
            raise ValueError(f"not a schema {SCHEMA} install state")
        tools = value.get("tools", {})
        if not isinstance(tools, dict) or not all(isinstance(v, str) for v in tools.values()):
            raise ValueError("tools maps names to entries")
        extras = value.get("extras", {})
        return cls(str(value.get("checkout", "")), dict(tools), frozenset(value.get("declined", [])),
                   _names(extras.get("added", [])), _names(extras.get("removed", [])))

    def to_bytes(self) -> bytes:
        return dump_json({"checkout": self.checkout, "declined": sorted(self.declined),
                          "extras": {"added": sorted(self.extras_added), "removed": sorted(self.extras_removed)},
                          "schema": SCHEMA, "tools": dict(sorted(self.tools.items()))})

    def with_tool(self, name: str, entry: str) -> InstallState:
        return replace(self, tools={**self.tools, name: entry})

    def add_extras(self, names: list[str]) -> InstallState:
        chosen = frozenset(normalize(n) for n in names)
        return replace(self, extras_added=self.extras_added | chosen, extras_removed=self.extras_removed - chosen)

    def remove_extras(self, names: list[str]) -> InstallState:
        chosen = frozenset(normalize(n) for n in names)
        return replace(self, extras_added=self.extras_added - chosen, extras_removed=self.extras_removed | chosen)

    def decline(self, names: list[str]) -> InstallState:
        return replace(self, declined=self.declined | frozenset(names))

    def accept(self, names: list[str]) -> InstallState:
        return replace(self, declined=self.declined - frozenset(names))


class StateDir:
    def __init__(self, path: Path, checkout: Path) -> None:
        self.path = path
        self.checkout = checkout

    @property
    def file(self) -> Path:
        return self.path / "state.json"

    def read(self) -> InstallState:
        found = read_state(self.file, InstallState.parse)
        if isinstance(found, Missing):
            return InstallState(str(self.checkout))
        if isinstance(found, Corrupt):
            raise InstallError("install state", f"{self.file} is unreadable ({found.reason})",
                               "move it aside and run `hermes pm install`")
        return found

    def lock(self, *, on_wait=None) -> Lease:
        self.path.mkdir(parents=True, exist_ok=True)
        return acquire(self.path / "install.lock", on_wait=on_wait)

    def write(self, lease: Lease, state: InstallState) -> bool:
        lease.fence()
        return write_if_changed(self.file, replace(state, checkout=str(self.checkout)).to_bytes())
