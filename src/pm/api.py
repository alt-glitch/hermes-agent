"""What the rest of Hermes asks pm for: extras, tools and side environments."""

import importlib.util
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from pm.artifacts.download import Progress
from pm.artifacts.packages import get
from pm.disk.fs import KernelLock
from pm.disk.receipt import Receipt
from pm.environments.generation import Family
from pm.environments.install import Session, Tool, selected_tools, tool_env_of
from pm.environments.project import Project, evaluate_marker, marker_environment
from pm.environments.state import normalize
from pm.environments.venv import current_abi, site_packages
from pm.errors import InstallError
from pm.layout import Layout


def find_tool(layout: Layout, name: str) -> Tool | None:
    """The tool this install has for *name* at the locked pin, or None. Reads records only."""
    found = selected_tools(layout, [name])
    return found[0] if found else None


def pinned(layout: Layout, name: str) -> str | None:
    """The version pm/lock.json pins for *name* on this machine, or None when it pins no build here."""
    session = Session(layout, say=lambda _line: None)
    pin = session.lock.get(name)
    return pin.version if pin is not None and session.supported(name) else None


def ensure_tool(layout: Layout, name: str, progress: Progress | None = None, *, verify: bool = False) -> Tool:
    """The tool for *name*, installed first when this install does not have it. *progress* hears each
    artifact's (bytes done, bytes total) while it downloads; an exception it raises stops the install
    and keeps the partial download for the next attempt. *verify*: an explicit install (`hermes egress
    install`): the store entry is checked against the lock and repaired even when present."""
    found = find_tool(layout, name)
    if found is not None and not verify:
        return found
    session = Session(layout, say=lambda line: print(line, file=sys.stderr))
    with session.lock_install() as lease:
        for dep in (*get(name).deps, name):
            if verify or find_tool(layout, dep) is None:
                session.install_tool(lease, dep, progress)
    found = find_tool(layout, name)
    if found is None:
        raise InstallError(name, "installed but not found in the store")
    return found


def tool_env(layout: Layout, names: Sequence[str] = (), base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment pm's installed tools contribute (PATH first entries, PLAYWRIGHT_BROWSERS_PATH)."""
    return tool_env_of(list(reversed(selected_tools(layout, names))), base)


def lazy_installs_allowed(layout: Layout) -> bool:
    """`security.allow_lazy_installs` (default true) and `HERMES_DISABLE_LAZY_INSTALLS`."""
    if layout.environ.get("HERMES_DISABLE_LAZY_INSTALLS", "").strip().lower() in ("1", "true", "yes", "on"):
        return False
    try:
        text = (layout.home / "config.yaml").read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return True
    except OSError:
        return False  # an unreadable config fails closed
    import re

    block = re.search(r"^security:\s*\n((?:[ \t]+.*\n?|\s*\n)*)", text, re.MULTILINE)
    value = re.search(r"^[ \t]+allow_lazy_installs:\s*(\S+)", block[1], re.MULTILINE) if block else None
    return value is None or value[1].strip("'\"").lower() not in ("false", "no", "off", "0")


class Extras:
    """The checkout's declared extras, for tools that need an optional dependency."""

    def __init__(self, layout: Layout, project: Project) -> None:
        self.layout = layout
        self.project = project

    @classmethod
    def load(cls, layout: Layout) -> Extras:
        return cls(layout, Project.load(layout.checkout))

    @classmethod
    def for_home(cls, home: Path, environ: Mapping[str, str]) -> Extras | None:
        """The extras of the install serving *home*, or None for a copy of Hermes with no
        `pyproject.toml` to read them from (pm imported from someone else's site-packages)."""
        layout = Layout.resolve({**environ, "HERMES_HOME": str(home)})
        return cls.load(layout) if (layout.checkout / "pyproject.toml").is_file() else None

    @property
    def declared(self) -> tuple[str, ...]:
        return tuple(sorted(self.project.extras))

    def supported(self, name: str) -> bool:
        return self.project.supported(name)

    def available(self, name: str) -> bool:
        """Every anchor module of the extra imports in this process (no import is executed)."""
        if not self.supported(name):
            return False
        for anchor in self.project.anchors_of(name):
            if anchor in sys.modules:
                continue
            try:
                if importlib.util.find_spec(anchor) is None:
                    return False
            except (ImportError, ValueError):
                return False
        return True

    def ensure(self, name: str) -> None:
        """Install the extra into a new generation and make it importable here. The new
        generation is built from the same lock, so every package this process already imported
        has the same version there; its site-packages joins `sys.path` after the current ones.
        Raises `InstallError` when refused or when this process cannot take it on."""
        extra = normalize(name)
        if self.available(extra):
            return
        if extra not in self.project.extras:
            raise InstallError("venv", f"{name!r} is not an extra this Hermes declares")
        if not self.supported(extra):
            gate = self.project.gates.get(extra, "")
            raise InstallError("venv", f"extra {name!r} is not supported on this platform "
                                       f"(gate: {gate!r}); the feature degrades without it")
        if not lazy_installs_allowed(self.layout):
            raise InstallError("venv", f"extra {name!r} is not installed and lazy installs are disabled",
                               f"hermes pm install --extra {name}")
        session = Session(self.layout, say=lambda line: print(line, file=sys.stderr))
        receipt = Receipt("sync")
        code = 1
        try:
            with session.lock_install() as lease:
                state = session.state_dir.read()
                if extra in state.extras_removed:
                    raise InstallError("venv", f"extra {name!r} was left out with --without",
                                       f"hermes pm install --extra {name}")
                session.state_dir.write(lease, state.add_extras([extra]))
                generation = session.sync_venv(lease, receipt)
                code = 0
        finally:
            receipt.finish(self.layout.receipts, code)
        self._adopt(generation.venv, Family(self.layout.venv_family), generation.id)

    def ensure_tool(self, name: str) -> None:
        """Install pm's tool *name* (ffmpeg, node, ...) into the store when this install does not have it
        and lazy installs are allowed. Raises `InstallError` when refused."""
        if find_tool(self.layout, name) is not None:
            return
        if not lazy_installs_allowed(self.layout):
            raise InstallError(name, "is not installed and lazy installs are disabled", f"hermes pm install {name}")
        ensure_tool(self.layout, name)

    def _adopt(self, venv: Path, family: Family, gen_id: str) -> None:
        found = site_packages(venv)
        if found is None:
            raise InstallError("venv", "the new generation has no site-packages")
        if str(found) not in sys.path:
            hold = family.lease(gen_id)  # held for the life of this process
            os.set_inheritable(hold.fd, False)
            sys.path.append(str(found))
            importlib.invalidate_caches()


class SideEnvironment(NamedTuple):
    """A built side environment: its site-packages, the requirements it was built from, and the
    interpreter ABI its compiled packages are for."""

    site: Path
    requirements: tuple[str, ...]
    abi: str
    lease: KernelLock | None = None  # held while this process imports from it, so `gc` keeps it

    @property
    def importable_here(self) -> bool:
        """Its compiled packages fit the running interpreter."""
        return self.abi == current_abi()

    @classmethod
    def selected(cls, layout: Layout, name: str, *, lease: bool = False) -> SideEnvironment | None:
        """The selected generation of side environment *name*, or None when it was never built. With
        *lease*, it is held against collection for as long as the returned value lives."""
        family = Family(layout.side_family(name))
        chosen = family.selected()
        if chosen is None or (site := site_packages(chosen.venv)) is None:
            return None
        hold = family.lease(chosen.id) if lease else None
        if hold is not None:
            os.set_inheritable(hold.fd, False)
        return cls(site, tuple(chosen.manifest.get("requirements", ())), str(chosen.manifest.get("abi", "")), hold)

    @classmethod
    def build(cls, layout: Layout, name: str, requirements: Sequence[str],
              constraints: Sequence[str] = ()) -> SideEnvironment:
        """Build (or reuse) side environment *name* holding exactly *requirements*, resolved so every
        package named in *constraints* keeps that version. Raises `InstallError`."""
        from pm.commands import environment_python

        environment_python(layout, name, requirements=list(requirements), constraints=list(constraints))
        built = cls.selected(layout, name)
        if built is None:
            raise InstallError("environment", f"{name} was built but has no site-packages")
        return built

    @staticmethod
    def applies(marker: str) -> bool:
        """A requirement's PEP 508 environment marker, evaluated for this machine and interpreter."""
        return evaluate_marker(marker, marker_environment())
