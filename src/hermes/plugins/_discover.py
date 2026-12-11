"""Finding plugins on disk and reading what they declare, without importing any of them.

A profile's plugins live in `<profile>/plugins/<id>/`; with `HERMES_ENABLE_PROJECT_PLUGINS` truthy, also
in `<cwd>/.hermes/plugins/<id>/` (a project plugin is code from whatever folder Hermes starts in, so it is
opt-in: `main`'s 10d719ac1b). A directory holding `plugin.toml` is a plugin for this API; one holding only
`plugin.yaml`/`plugin.yml`/`plugin.json` was written for `main`'s plugin API and is listed, never loaded.
"""

from __future__ import annotations

import enum
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.scalars import parse_bool

if TYPE_CHECKING:
    from hermes_plugin import Manifest

    from hermes.core.home import Home

PLUGINS_DIR = "plugins"
PROJECT_ENV = "HERMES_ENABLE_PROJECT_PLUGINS"
STAGING_PREFIXES = (".install-", ".update-", ".remove-")
PREVIOUS_MANIFESTS = ("plugin.yaml", "plugin.yml", "plugin.json")
# Folders other tools leave in a plugin root that are never plugins (`main`'s 30-45 of plugin_identity.py).
_NOT_PLUGINS = frozenset({"node_modules", "__pycache__", "__MACOSX"})


class Origin(enum.StrEnum):
    USER = "user"
    PROJECT = "project"
    PORT = "port"  # a port shipped with Hermes, loaded for the user's previous-API plugin of the same id


def ports_root() -> Path:
    """The ports shipped with this Hermes (`<checkout>/plugins`): part of the release the user runs, so their
    code is pinned by it like the rest of Hermes."""
    return Path(__file__).resolve().parents[3] / PLUGINS_DIR


def port_of(plugin_id: str) -> Path | None:
    """The shipped port of *plugin_id*, when there is one."""
    if not _candidate(plugin_id) or "/" in plugin_id or "\\" in plugin_id:
        return None
    folder = ports_root() / plugin_id
    return folder if (folder / "plugin.toml").is_file() else None


@dataclass(frozen=True, slots=True)
class Found:
    """One plugin directory as discovery saw it. `manifest` is None when it could not be read; `problems`
    says why (or what else is wrong). `previous_api` marks a plugin written for `main`'s API."""

    id: str
    path: Path
    origin: Origin
    manifest: Manifest | None
    problems: tuple[str, ...] = ()
    previous_api: bool = False


def plugins_root(home: Home) -> Path:
    return home.path / PLUGINS_DIR


def roots(home: Home, environ: Mapping[str, str], cwd: Path | None) -> tuple[tuple[Path, Origin], ...]:
    """Where to look, in order; a later root's plugin with the same id is reported as a clash, never loaded
    over an earlier one."""
    found: list[tuple[Path, Origin]] = [(plugins_root(home), Origin.USER)]
    if cwd is not None and parse_bool(environ.get(PROJECT_ENV, "")):
        found.append((cwd / ".hermes" / PLUGINS_DIR, Origin.PROJECT))
    return tuple(found)


def has_any(home: Home) -> bool:
    """Whether the profile could hold a plugin at all: one listdir, no parse. Lets a process with no
    plugins skip importing the plugin API."""
    try:
        with os.scandir(plugins_root(home)) as entries:
            return any(_candidate(entry.name) and entry.is_dir() for entry in entries)
    except OSError:
        return False


UNLOADED_NOTE = "a plugin written for the previous plugin API: not loaded; see `hermes plugins list`"


def unloaded(home: Home, plugin_id: str) -> str | None:
    """`UNLOADED_NOTE` when the profile has a plugin *plugin_id* written for `main`'s plugin API (which
    this build finds and does not load), else None. For a surface that meets the id elsewhere (a model
    provider, a toolset) and must say why nothing answers to it. One stat per manifest name, no parse."""
    if not plugin_id or not _candidate(plugin_id) or "/" in plugin_id:
        return None
    folder = plugins_root(home) / plugin_id
    if (folder / "plugin.toml").is_file() or not any((folder / old).is_file() for old in PREVIOUS_MANIFESTS):
        return None
    return None if port_of(plugin_id) is not None else UNLOADED_NOTE


def scan(home: Home, environ: Mapping[str, str], cwd: Path | None = None) -> tuple[Found, ...]:
    """Every plugin directory in every root, in root order then name order."""
    seen: set[str] = set()
    out: list[Found] = []
    for root, origin in roots(home, environ, cwd):
        for found in _scan_root(root, origin):
            if found.id in seen:
                out.append(Found(found.id, found.path, origin, None,
                                 (f"another plugin with the id {found.id!r} is already installed; this copy is "
                                  "not loaded",)))
                continue
            seen.add(found.id)
            out.append(found)
    return tuple(out)


def _candidate(name: str) -> bool:
    return not name.startswith((".", "_")) and name not in _NOT_PLUGINS


def _scan_root(root: Path, origin: Origin) -> list[Found]:
    try:
        names = sorted(entry.name for entry in os.scandir(root) if _candidate(entry.name) and entry.is_dir())
    except OSError:
        return []
    out = []
    for name in names:
        found = read(root / name, origin)
        if found is not None and found.previous_api and origin is Origin.USER and (port := port_of(name)):
            found = _port(name, port, found)
        if found is not None:
            out.append(found)
    return out


def _port(name: str, port: Path, previous: Found) -> Found:
    """The shipped port standing in for the user's previous-API plugin *name*: same id, so the same on/off
    lists, settings and data folder; the user's directory is left as it is (`main` still finds it there)."""
    found = read(port, Origin.PORT)
    if found is None or found.manifest is None or found.problems or found.id != name:
        return previous
    return found


def read(path: Path, origin: Origin) -> Found | None:
    """The plugin at *path*, or None when the directory is not a plugin at all."""
    from hermes_plugin import MANIFEST_NAME, ManifestError, load_manifest

    name = path.name
    if not (path / MANIFEST_NAME).is_file():
        if any((path / old).is_file() for old in PREVIOUS_MANIFESTS):
            return Found(name, path, origin, None, ("written for the previous plugin API (plugin.yaml); it needs "
                                                    "porting to plugin.toml",), previous_api=True)
        return None
    try:
        manifest = load_manifest(path)
    except ManifestError as error:
        return Found(name, path, origin, None, tuple(str(p) for p in error.problems))
    if manifest.id != name:
        return Found(name, path, origin, manifest,
                     (f"the directory is named {name!r} but plugin.toml says id = {manifest.id!r}; they must match",))
    return Found(name, path, origin, manifest)
