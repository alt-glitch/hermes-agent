"""A plugin's Python packages (`[plugin] python`, exact pins), kept out of Hermes' own environment.

Each plugin's pins go into a side environment of its own, `<profile>/environments/plugin-<id>/` (built by
pm with the install's Python and uv), resolved so every package Hermes already has keeps its version: the
running environment's versions are the constraints. So a plugin can never change a package Hermes
imports, and a pin that contradicts one is refused when it is prepared, with uv's words, not at the
first import. At activation the environment's site-packages joins the import path after Hermes' own.

It is prepared when a person turns the plugin on, where they see it (`hermes plugins install` after they
agree, `hermes plugins enable`, the desktop's enable): `main`'s rule that dependency resolution belongs to the
enable transaction, and that a decline leaves the plugin installed but off. A plugin already enabled whose pins
this build has not prepared (an upgrade from `main`, a Hermes update) gets them after `hermes update` and at
the next start, never inside a turn (`installation.prepared`).
"""

import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

from hermes_plugin import Manifest

from hermes.core.home import Home, remove_tree
from pm import InstallError, Layout, SideEnvironment

_NAME = re.compile(r"[-_.]+")
_PREFIX = "plugin-"  # a plugin's side environment is `plugin-<id>`


@dataclass(frozen=True, slots=True)
class Pin:
    text: str      # as the manifest wrote it
    name: str      # normalized distribution name
    version: str


def canonical(name: str) -> str:
    """PEP 503 normalization: `Foo_Bar` and `foo-bar` are one distribution."""
    return _NAME.sub("-", name).lower()


def pins(manifest: Manifest) -> tuple[Pin, ...]:
    """The manifest's pins that apply to this machine (a pin whose marker is false is not needed here)."""
    found = []
    for text in manifest.python:
        requirement, _, marker = text.partition(";")
        if marker.strip() and not SideEnvironment.applies(marker.strip()):
            continue
        name, _, version = requirement.partition("==")
        found.append(Pin(text.strip(), canonical(name.split("[", 1)[0].strip()), version.strip()))
    return tuple(found)


def _environment(plugin: Manifest) -> str:
    return _PREFIX + plugin.id


def _installed(paths: Iterable[str] | None = None) -> dict[str, str]:
    found = metadata.distributions() if paths is None else metadata.distributions(path=list(paths))
    return {canonical(dist.metadata["Name"] or ""): dist.version for dist in found if dist.metadata["Name"]}


def _layout(home: Home, environ: Mapping[str, str]) -> Layout:
    return Layout.resolve({**environ, "HERMES_HOME": str(home.path)})


def unmet(manifest: Manifest, home: Home, environ: Mapping[str, str]) -> list[str]:
    """Pins neither Hermes' environment nor the plugin's prepared one satisfies (empty: nothing to do)."""
    wanted = pins(manifest)
    if not wanted:
        return []
    have = _installed()
    side = SideEnvironment.selected(_layout(home, environ), _environment(manifest))
    extra = _installed([str(side.site)]) if side is not None and side.importable_here else {}
    return [p.text for p in wanted if have.get(p.name) != p.version and extra.get(p.name) != p.version]


def constraints() -> list[str]:
    """Every distribution of the running environment at its version, so a plugin's resolution keeps them."""
    return sorted(f"{name}=={version}" for name, version in _installed().items() if name and "+" not in version)


def prepare(manifest: Manifest, home: Home, environ: Mapping[str, str]) -> None:
    """Build the plugin's side environment with its pins (no-op when nothing is unmet). Raises `InstallError`
    with uv's reason when a pin cannot be had or would change a package Hermes uses."""
    if not unmet(manifest, home, environ):
        return
    needed = [p.text for p in pins(manifest) if _installed().get(p.name) != p.version]
    built = SideEnvironment.build(_layout(home, environ), _environment(manifest), needed, constraints())
    if not built.importable_here:
        raise InstallError(manifest.id, "its packages were built for another Python than the one running Hermes",
                           f"run `hermes plugins enable {manifest.id}` again after updating Hermes")


def activate(manifest: Manifest, home: Home, environ: Mapping[str, str]) -> SideEnvironment | None:
    """Make the plugin's prepared packages importable in this process (appended after Hermes' own). Raises
    `InstallError` naming the pins when they were never prepared. The returned environment's lease must be
    kept for as long as the plugin is in use."""
    if not pins(manifest):
        return None
    missing = unmet(manifest, home, environ)
    if missing:
        raise InstallError(manifest.id, "needs " + ", ".join(missing),
                           f"run `hermes plugins enable {manifest.id}` to prepare them")
    side = SideEnvironment.selected(_layout(home, environ), _environment(manifest), lease=True)
    if side is not None and str(side.site) not in sys.path:
        sys.path.append(str(side.site))
    return side


def import_path(manifest: Manifest, home: Home, environ: Mapping[str, str]) -> tuple[str, ...]:
    """Where a child Python finds the plugin's prepared packages (empty when Hermes' own environment has them all
    or the plugin pins none)."""
    if not pins(manifest):
        return ()
    side = SideEnvironment.selected(_layout(home, environ), _environment(manifest))
    return (str(side.site),) if side is not None and side.importable_here else ()


def remove(home: Home, plugin: Path) -> None:
    """Delete the side environment of the plugin installed at *plugin* (`<profile>/plugins/<id>`) with it."""
    root = _layout(home, {}).side_family(_PREFIX + plugin.name)
    if root.is_dir():
        remove_tree(root)
