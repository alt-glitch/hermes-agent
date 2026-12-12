"""Install: make this checkout's tools and Python environment match the lock, idempotently.

Every operation derives its work from the state on disk: the lock, `store.json`, the install
state and each family's selection. When they already agree the operation reads them and returns
(no hashing, no subprocess, no write). Otherwise it takes the install lock, then the store lock
(always in that order), re-reads, and converges: a kill at any point leaves records naming only
whole trees, and the next run picks up from what is on disk.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from pm.artifacts.lockfile import Lock, LockError, Pin
from pm.artifacts.packages import PACKAGES, Package, Role, closure, get, lookup
from pm.artifacts.target import Target
from pm.disk.lease import Lease, LeaseRecord
from pm.disk.receipt import Receipt
from pm.disk.store import EntryRecord, Store, StoreState, unpackable
from pm.environments.generation import Family, Generation
from pm.environments.project import Project
from pm.environments.state import InstallState, StateDir
from pm.environments.venv import build as build_venv
from pm.environments.venv import child_env, inputs_digest
from pm.errors import InstallError
from pm.layout import Layout

if TYPE_CHECKING:
    from pm.artifacts.download import Progress

type Say = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    version: str
    entry: Path
    binary: Path | None
    env: Mapping[str, str | tuple[str, ...]]

    @property
    def executable(self) -> Path:
        if self.binary is None:
            raise InstallError(self.name, "has no executable on this platform")
        return self.binary


class Session:
    """The collaborators of one pm operation, read once."""

    def __init__(self, layout: Layout, say: Say = print, *, trust_recorded: bool = False) -> None:
        self.layout = layout
        self.say = say
        self.trust_recorded = trust_recorded
        try:
            self.lock = Lock.load(layout.lock_file)
        except LockError as error:
            raise InstallError("lock", str(error)) from None
        self.store = Store(layout.store)
        self.state_dir = StateDir(layout.state, layout.checkout)

    @property
    def target(self) -> Target:
        return self.layout.target

    def waiting(self, what: str) -> Callable[[LeaseRecord | None], None]:
        def tell(record: LeaseRecord | None) -> None:
            holder = f" (process {record.holder.pid})" if record is not None else ""
            self.say(f"waiting for another pm operation on the {what}{holder}…")

        return tell

    def lock_install(self) -> Lease:
        lease = self.state_dir.lock(on_wait=self.waiting("install state"))
        try:
            from pm.environments.migrate import take_over

            take_over(self, lease)
        except BaseException:
            lease.release()
            raise
        return lease

    def lock_store(self) -> Lease:
        self.layout.store.mkdir(parents=True, exist_ok=True)
        return self.store.lock(on_wait=self.waiting("tool store"))

    # --- what a bare install carries ---------------------------------------------------------

    def supported(self, name: str) -> bool:
        pin = self.lock.get(name)
        return pin is not None and name in PACKAGES and unpackable(get(name), pin, self.target)

    def required(self) -> list[str]:
        return [n for n in self.lock.names if n in PACKAGES and get(n).role is Role.REQUIRED and self.supported(n)]

    def defaults(self, state: InstallState) -> list[str]:
        return [n for n in self.lock.names if n in PACKAGES and get(n).role is Role.DEFAULT
                and self.supported(n) and n not in state.declined]

    # --- tools -----------------------------------------------------------------------------

    def current_entry(self, name: str, state: InstallState, records: StoreState) -> EntryRecord | None:
        """The entry this install uses for *name*, when it is the locked pin and on disk."""
        pin = self.lock.get(name)
        entry = records.entries.get(state.tools.get(name, ""))
        if pin is None or entry is None or not entry.matches(pin, self.target):
            return None
        if str(self.layout.state) not in entry.users:  # GC could reclaim this tree
            return None
        path = self.store.path(entry.name)
        return entry if not path.is_symlink() and path.is_dir() else None

    def install_tool(self, install: Lease, name: str, progress: Progress | None) -> EntryRecord:
        """Publish (if needed) and select *name* for this install. The store records this install
        as a user before the install state names the entry (PM-03)."""
        pin, package = self._pin(name), get(name)
        if self.trust_recorded:
            current = self.current_entry(name, self.state_dir.read(), self.store.read())
            if current is not None:
                return current
        with self.lock_store() as store_lease:
            entry = self.store.ensure(store_lease, package, pin, self.target, str(self.layout.state),
                                      mirror_file=self.layout.mirror_file, progress=progress)
        self.state_dir.write(install, self.state_dir.read().with_tool(name, entry.name))
        return entry

    def _pin(self, name: str) -> Pin:
        pin = self.lock.get(name)
        if pin is None or name not in PACKAGES:
            raise InstallError(name, "not in pm/lock.json")
        if not self.supported(name):
            raise InstallError(name, f"no build for {self.target.value}")
        return pin

    def tool(self, name: str, entry: EntryRecord) -> Tool:
        return make_tool(get(name), entry, self.store.path(entry.name), self.target)

    # --- the app venv ----------------------------------------------------------------------

    def project(self) -> Project:
        try:
            return Project.load(self.layout.checkout)
        except (OSError, ValueError) as error:
            raise InstallError("venv", f"cannot read {self.layout.checkout / 'pyproject.toml'}: {error}") from None

    def venv_plan(self, state: InstallState, records: StoreState) -> tuple[str, frozenset[str]] | None:
        """(inputs digest, extras) the venv should be built from, or None when the interpreter or
        uv is not installed for this checkout yet."""
        python, uv = self.current_entry("python", state, records), self.current_entry("uv", state, records)
        if python is None or uv is None:
            return None
        extras = self.project().default_selection(state.extras_added, state.extras_removed)
        return inputs_digest(self.layout.checkout, extras=extras, groups=(), python=f"{python.name}:{python.digest}",
                             uv=uv.name), extras

    def venv_current(self, state: InstallState, records: StoreState) -> bool:
        plan = self.venv_plan(state, records)
        selected = Family(self.layout.venv_family).selected()
        return plan is not None and selected is not None and selected.manifest.get("inputs") == plan[0]

    def runtime(self, install: Lease | None) -> tuple[Tool, Tool]:
        """The store Python and uv this install builds environments with; installed when missing
        and *install* (the install lease) is given."""
        tools = []
        for name in ("python", "uv"):
            entry = self.current_entry(name, self.state_dir.read(), self.store.read())
            if entry is None:
                if install is None:
                    raise InstallError(name, "not installed", "run `hermes pm install`")
                entry = self.install_tool(install, name, None)
            tools.append(self.tool(name, entry))
        return tools[0], tools[1]

    def sync_venv(self, install: Lease, receipt: Receipt, *, rebuild: bool = False) -> Generation:
        python, uv = self.runtime(install)
        state, records = self.state_dir.read(), self.store.read()
        plan = self.venv_plan(state, records)
        assert plan is not None  # both tools were just installed
        inputs, extras = plan
        family = Family(self.layout.venv_family)
        selected = family.selected()
        receipt.feature_list = sorted(extras)
        if selected is not None and selected.manifest.get("inputs") == inputs and not rebuild:
            receipt.venv_rebuild = {"ok": False, "reason": "already in sync"}
            return selected
        with family.acquire(on_wait=self.waiting("dependency environment")) as family_lease:
            generation = build_venv(family, family_lease, python=python.executable, uv=uv.executable,
                                    checkout=self.layout.checkout, inputs=inputs, extras=extras, groups=(),
                                    env=child_env(self.layout.environ, uv_cache=self.layout.uv_cache,
                                                  extra=tool_env_of([python, uv])))
        receipt.venv_rebuild = {"ok": True, "reason": "rebuilt" if rebuild else "inputs changed"}
        receipt.changed = True
        return generation


def make_tool(package: Package, entry: EntryRecord, path: Path, target: Target) -> Tool:
    relative = package.binary_path(target)
    binary = path / relative if relative is not None else None
    env: dict[str, str | tuple[str, ...]] = {}
    if package.on_path and binary is not None:
        env["PATH"] = (str(binary.parent),)
    for key, template in package.env.items():
        env[key] = template.format(entry=path, store=path.parent)
    return Tool(package.name, entry.version, path, binary, env)


def tool_env_of(tools: Sequence[Tool], base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment *tools* contribute, over *base* (PATH entries are prepended in order)."""
    import os

    env = dict(base or {})
    path_entries: list[str] = []
    for tool in tools:
        for key, value in tool.env.items():
            if isinstance(value, tuple):
                path_entries.extend(v for v in value if v not in path_entries)
            else:
                env[key] = value
    if path_entries:
        rest = env.get("PATH", "")
        env["PATH"] = os.pathsep.join([*path_entries, *([rest] if rest else [])])
    return env


def resolved_names(session: Session, names: Sequence[str]) -> list[str]:
    return closure(list(names))


def selected_tools(layout: Layout, names: Sequence[str] = ()) -> list[Tool]:
    """The tools this install has, in lock order (or *names*' order), without installing any."""
    session = Session(layout, say=lambda _line: None)
    state, records = session.state_dir.read(), session.store.read()
    chosen = list(names) or session.lock.names
    tools = []
    for name in chosen:
        if name not in PACKAGES:
            continue
        entry = session.current_entry(name, state, records)
        if entry is not None:
            tools.append(session.tool(name, entry))
    return tools


def lookup_binary(package: Package, target: Target) -> str | None:
    return lookup(package.binary, target)
