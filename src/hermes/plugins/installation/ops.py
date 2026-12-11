"""Install, update, remove, enable and disable, each one transaction on a profile's disk.

A profile moves between three states per plugin: absent, installed (not enabled), enabled. Every
operation stages its work in `plugins/.install-*` (or `.update-*`, `.remove-*`), validates it, then makes
it visible by renames, then writes the install record, then the config list. A crash at any point leaves
the old state or the new one plus staging folders; `repair()` (run before every operation) removes the
staging folders and undoes a half-swapped update. An operation on one plugin touches only that plugin's
directory, record row, list entries and nothing else.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.fs import read_json, write_json
from hermes.plugins.runtime import discover
from hermes.plugins.installation import fetch, records
from hermes.plugins.installation.fetch import FetchError, Source
from hermes.plugins.installation.records import CatalogPin, Record

if TYPE_CHECKING:
    from hermes_plugin import Manifest

    from hermes.core.home import Home

Step = Callable[[str], None]
"""Called with the name of each step just before it runs (`staged`, `swapped`, `recorded`, `listed`): a
fault-injection point for the lifecycle property test; production passes nothing."""


class PluginOpError(Exception):
    """The operation was refused or failed; nothing changed. The message is for a person."""


@dataclass(frozen=True, slots=True)
class Installed:
    id: str
    manifest: Manifest
    record: Record
    replaced: bool


def _nothing(step: str) -> None:
    return None


def _staging(root: Path, prefix: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=root))


def install(home: Home, source: Source, *, force: bool = False, catalog: CatalogPin | None = None,
            pinned: bool = False, step: Step = _nothing, expect_id: str = "",
            confirm: Callable[[Manifest, Path], bool] | None = None) -> Installed:
    """Fetch *source*, check it is a plugin for this API, and put it in place under its id."""
    from hermes_plugin import API_VERSION, ManifestError, load_manifest

    root = discover.plugins_root(home)
    repair(home)
    staging = _staging(root, ".install-")
    try:
        try:
            tree, revision = fetch.into(source, staging)
        except (FetchError, OSError) as error:
            raise PluginOpError(str(error)) from None
        try:
            manifest = load_manifest(tree)
        except ManifestError as error:
            if any((tree / old).is_file() for old in discover.PREVIOUS_MANIFESTS):
                raise PluginOpError("this plugin is written for the previous plugin API (plugin.yaml) and does not "
                                    "load in this Hermes; it needs porting to plugin.toml") from None
            raise PluginOpError("plugin.toml has problems:\n  " + "\n  ".join(map(str, error.problems))) from None
        if not API_VERSION.loads(manifest.api):
            raise PluginOpError(f"{manifest.id} needs plugin API {manifest.api}; this Hermes offers {API_VERSION}: "
                                "update Hermes first")
        if expect_id and manifest.id != expect_id:
            raise PluginOpError(f"the update is plugin {manifest.id!r}, not {expect_id!r}")
        target = root / manifest.id
        replaced = target.exists()
        if replaced and not force:
            raise PluginOpError(f"{manifest.id} is already installed (use --force to replace it, or "
                                f"`hermes plugins update {manifest.id}`)")
        if confirm is not None and not confirm(manifest, tree):
            raise PluginOpError("Installation cancelled; nothing was changed.")
        record = Record(source.recorded, revision, pinned, source.subdir, catalog)
        step("staged")
        intent = _intent(root, manifest.id)
        write_json(intent, record.to_json())
        _swap(root, tree, target, step)
        step("swapped")
        records.put(root, manifest.id, record)
        intent.unlink(missing_ok=True)
        step("recorded")
        return Installed(manifest.id, manifest, record, replaced)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _intent(root: Path, plugin_id: str) -> Path:
    """The record an install is about to publish, written before its tree moves into place, so a crash between
    the move and the record is finished by `repair` instead of leaving a tree Hermes does not know it put there.
    It lives in the plugins folder, never in the plugin's tree, so no repository can ship one."""
    return root / f".intent-{plugin_id}.json"


def _swap(root: Path, tree: Path, target: Path, step: Step) -> None:
    """Put *tree* at *target*; an existing target is renamed aside first and deleted after."""
    aside = None
    if target.exists():
        aside = Path(tempfile.mkdtemp(prefix=f".remove-{target.name}-", dir=root))
        os.replace(target, aside / "tree")
        step("aside")
    os.replace(tree, target)
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)


def remove(home: Home, plugin_id: str, *, step: Step = _nothing) -> None:
    """Delete an installed plugin, its record row and its config list entries. Its settings and data
    folder are kept (a reinstall finds them); `hermes plugins remove` says so."""
    root = discover.plugins_root(home)
    repair(home)
    target = root / plugin_id
    if not _safe_id(plugin_id) or not target.is_dir():
        raise PluginOpError(f"No plugin named {plugin_id!r} is installed.")
    aside = Path(tempfile.mkdtemp(prefix=f".remove-{plugin_id}-", dir=root))
    os.replace(target, aside / "tree")
    step("swapped")
    records.drop(root, plugin_id)
    step("recorded")
    set_lists(home, plugin_id, enabled=None)
    step("listed")
    shutil.rmtree(aside, ignore_errors=True)


def set_lists(home: Home, plugin_id: str, *, enabled: bool | None) -> None:
    """`True`: in `plugins.enabled`, out of `plugins.disabled`. `False`: the reverse. `None`: in neither.
    Only this id's entries change; a list the user never wrote is created only when the id joins it."""
    from hermes.core.config.store import ConfigStore

    def change(doc) -> None:  # type: ignore[no-untyped-def]
        section = doc.data.get("plugins")
        section = section if isinstance(section, dict) else {}
        for key, joins in (("enabled", enabled is True), ("disabled", enabled is False)):
            current = section.get(key)
            current = list(current) if isinstance(current, list) else None
            kept = [v for v in current or [] if v != plugin_id]
            wanted = [*kept, plugin_id] if joins else kept
            if wanted != (current or []) or (joins and current is None):
                doc.set(("plugins", key), wanted)

    ConfigStore(home.path).update(change)


def enable(home: Home, plugin_id: str) -> None:
    """Turn an installed, usable plugin on (refused, with the reasons, for one that cannot load)."""
    from hermes.plugins.runtime.host import Plugins, State

    entry = Plugins.open(home).entry(plugin_id)
    if entry is None:
        raise PluginOpError(f"No plugin named {plugin_id!r}. Run `hermes plugins list` to see installed plugins.")
    if entry.state not in (State.ENABLED, State.NOT_ENABLED, State.DISABLED) or entry.manifest is None:
        raise PluginOpError(f"{plugin_id} cannot be enabled ({entry.state}):\n  " + "\n  ".join(entry.problems))
    missing = missing_packages(entry.manifest)
    if missing:
        raise PluginOpError(f"{plugin_id} needs Python packages this Hermes does not have: {', '.join(missing)}. "
                            "Installing plugin packages is not in this build yet.")
    set_lists(home, plugin_id, enabled=True)


def disable(home: Home, plugin_id: str) -> None:
    from hermes.plugins.runtime.host import Plugins

    if Plugins.open(home).entry(plugin_id) is None:
        raise PluginOpError(f"No plugin named {plugin_id!r}. Run `hermes plugins list` to see installed plugins.")
    set_lists(home, plugin_id, enabled=False)


def missing_packages(manifest: Manifest) -> list[str]:
    """The manifest's exact pins this environment does not satisfy."""
    from importlib import metadata

    missing = []
    for pin in manifest.python:
        requirement = pin.split(";", 1)[0].strip()
        name, _, version = requirement.partition("==")
        name = name.split("[", 1)[0].strip()
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            installed = ""
        if installed != version.strip():
            missing.append(pin)
    return missing


def update(home: Home, plugin_id: str, *, catalog_dir: Path | None = None, step: Step = _nothing) -> Installed:
    """Fetch the plugin again from where it was installed (a catalog install moves to the catalog's current
    pin; a git install to the repository's newest commit; a directory install copies the directory again)."""
    root = discover.plugins_root(home)
    record = records.read(root).get(plugin_id)
    if not (root / plugin_id).is_dir():
        raise PluginOpError(f"No plugin named {plugin_id!r} is installed.")
    if record is None:
        raise PluginOpError(f"{plugin_id} was not installed by Hermes (no install record), so there is nothing "
                            "to update it from; reinstall it with `hermes plugins install <source> --force`")
    pin = record.catalog
    if pin is not None:
        from hermes.plugins.installation import catalog as _catalog

        entry = _catalog.find(pin.name, catalog_dir)
        if entry is None:
            raise PluginOpError(f"{pin.name} is no longer in the plugin catalog")
        source = entry.source()
        pin = entry.pin()
    elif record.source.startswith(("https://", "file://")):
        source = Source("git", record.source, subdir=record.subdir)
    else:
        source = Source("path", record.source)
    return install(home, source, force=True, catalog=pin, pinned=record.pinned, step=step, expect_id=plugin_id)


def _safe_id(plugin_id: str) -> bool:
    return bool(plugin_id) and "/" not in plugin_id and "\\" not in plugin_id and plugin_id not in (".", "..") \
        and not plugin_id.startswith(".")


def repair(home: Home) -> list[str]:
    """Finish what a crash interrupted, idempotently: an update whose new tree never arrived gets its old one
    back; an install whose tree arrived gets its record; every other staging folder and intent is deleted; a
    record row without a directory is dropped."""
    root = discover.plugins_root(home)
    done: list[str] = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return done
    restored = _restore_aside(root, names, done)
    for name in names:
        if not (name.startswith(".intent-") and name.endswith(".json")):
            continue
        plugin_id = name.removeprefix(".intent-").removesuffix(".json")
        record = Record.parse(read_json(root / name))
        if record is not None and plugin_id not in restored and _safe_id(plugin_id) and (root / plugin_id).is_dir():
            records.put(root, plugin_id, record)
            done.append(f"recorded {plugin_id}")
        (root / name).unlink(missing_ok=True)
    for plugin_id in list(records.read(root)):
        if not (root / plugin_id).is_dir():
            records.drop(root, plugin_id)
            done.append(f"dropped the record of {plugin_id}")
    return done


def _restore_aside(root: Path, names: list[str], done: list[str]) -> set[str]:
    restored: set[str] = set()
    for name in names:
        path = root / name
        if not name.startswith(discover.STAGING_PREFIXES) or not path.is_dir():
            continue
        if name.startswith(".remove-") and (path / "tree").is_dir():
            plugin_id = name.removeprefix(".remove-").rsplit("-", 1)[0]
            if _safe_id(plugin_id) and not (root / plugin_id).exists() and plugin_id in records.read(root):
                os.replace(path / "tree", root / plugin_id)
                restored.add(plugin_id)
                done.append(f"restored {plugin_id}")
        shutil.rmtree(path, ignore_errors=True)
        done.append(f"removed {name}")
    return restored
