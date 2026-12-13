"""Install, update, remove, enable and disable, each one transaction on a profile's disk.

A profile moves between three states per plugin: absent, installed (not enabled), enabled. Every
operation stages its work in `plugins/.install-*` (or `.update-*`, `.remove-*`), validates it, then makes
it visible by renames, then writes the install record, then the config list. A crash at any point leaves
the old state or the new one plus staging folders; `repair()` (run before every operation) removes the
staging folders and undoes a half-swapped update. An operation on one plugin touches only that plugin's
directory, record row, list entries and nothing else.
"""

import os
import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.config.store import ConfigStore
from hermes.core.fs import FileLock, read_json, write_json
from hermes.plugins import requirements
from hermes.plugins.installation import catalog, fetch, records
from hermes.plugins.installation.fetch import FetchError, Source
from hermes.plugins.installation.records import CatalogPin, Record
from hermes.plugins.runtime import discover
from pm import InstallError

if TYPE_CHECKING:
    from hermes_plugin import Manifest

    from hermes.core.config.yaml import Document
    from hermes.core.home import Home

Step = Callable[[str], None]
"""Called with the name of each step just before it runs (`staged`, `swapped`, `recorded`, `listed`): a
fault-injection point for the lifecycle property test; production passes nothing."""


class PluginOpError(Exception):
    """The operation was refused or failed; nothing changed. The message is for a person."""


class Changed(PluginOpError):
    """The user reviewed different bytes."""


def resolve(identifier: str, *, ref: str = "", allow_removed: bool = False) -> tuple[Source, CatalogPin | None]:
    """The CLI and Desktop install the same source at the same pin, including offline shipped ports."""
    try:
        source = fetch.parse(identifier, cwd=Path.cwd())
    except FetchError as error:
        raise PluginOpError(str(error)) from None
    pin = None
    catalog_name = source.catalog
    if source.kind == "catalog":
        if port := discover.port_of(source.location):
            source = Source("path", str(port))
        else:
            entry = catalog.find(source.location)
            if entry is None:
                raise PluginOpError(f"'{source.location}' is not in the plugin catalog. Search it with: "
                                    f"hermes plugins search {source.location}")
            source, pin = entry.source(), entry.pin()
    if not allow_removed and (reason := catalog.recalled(catalog_name or identifier, source.location)):
        raise PluginOpError(f"Refusing to install {identifier}: it was removed from the plugin catalog ({reason}).")
    if ref:
        if identifier.strip().startswith("catalog:") and source.revision != ref:
            raise Changed("The catalog pin changed. Open the catalog and review this plugin again.")
        if source.kind != "git":
            raise PluginOpError("--ref applies to a git source, not a directory")
        source = replace(source, revision=ref)
        if pin is not None and pin.sha != ref:
            pin = None  # The user chose another commit, which has no catalog endorsement.
    return source, pin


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


def _fetch(source: Source, staging: Path) -> tuple[Path, str, Manifest]:
    from hermes_plugin import API_VERSION, ManifestError, load_manifest

    try:
        tree, revision = fetch.into(source, staging)
        manifest = load_manifest(tree)
    except (FetchError, OSError) as error:
        raise PluginOpError(str(error)) from None
    except ManifestError as error:
        if any((tree / old).is_file() for old in discover.PREVIOUS_MANIFESTS):
            raise PluginOpError("this plugin is written for the previous plugin API (plugin.yaml) and does not "
                                "load in this Hermes; it needs porting to plugin.toml (`hermes plugins doctor "
                                "<its folder>` lists what each part becomes)") from None
        raise PluginOpError("plugin.toml has problems:\n  " + "\n  ".join(map(str, error.problems))) from None
    if not API_VERSION.loads(manifest.api):
        raise PluginOpError(f"{manifest.id} needs plugin API {manifest.api}; this Hermes offers {API_VERSION}: "
                            "update Hermes first")
    return tree, revision, manifest


def inspect(source: Source) -> tuple[Manifest, str]:
    """Inspect without importing code or touching a profile."""
    with tempfile.TemporaryDirectory(prefix="hermes-review-") as directory:
        _, revision, manifest = _fetch(source, Path(directory))
        return manifest, revision


def lock(home: Home) -> FileLock:
    """One writer per profile. Crash repair must never discard another installer's staging tree."""
    return FileLock.beside(discover.plugins_root(home))


def install(home: Home, source: Source, *, force: bool = False, catalog: CatalogPin | None = None,
            pinned: bool = False, step: Step = _nothing, expect_id: str = "",
            reviewed: str | None = None,
            confirm: Callable[[Manifest, Path], bool] | None = None) -> Installed:
    """Fetch *source*, check it is a plugin for this API, and put it in place under its id."""
    with lock(home):
        return _install(home, source, force, catalog, pinned, step, expect_id, reviewed, confirm)


def _install(home: Home, source: Source, force: bool, catalog: CatalogPin | None, pinned: bool,
             step: Step, expect_id: str, reviewed: str | None,
             confirm: Callable[[Manifest, Path], bool] | None) -> Installed:
    root = discover.plugins_root(home)
    repair(home)
    staging = _staging(root, ".install-")
    try:
        tree, revision, manifest = _fetch(source, staging)
        if reviewed is not None and reviewed != revision:
            raise Changed("The source changed after review. Inspect the new revision before installing.")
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
        _swap(root, tree, target, record, step)
        step("swapped")
        records.put(root, manifest.id, record)
        _intent(root, manifest.id).unlink(missing_ok=True)
        step("recorded")
        return Installed(manifest.id, manifest, record, replaced)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _intent(root: Path, plugin_id: str) -> Path:
    """The record an install is about to publish, written before its tree moves into place, so a crash between
    the move and the record is finished by `repair` instead of leaving a tree Hermes does not know it put there.
    It lives in the plugins folder, never in the plugin's tree, so no repository can ship one."""
    return root / f".intent-{plugin_id}.json"


def _swap(root: Path, tree: Path, target: Path, record: Record, step: Step) -> None:
    """Put *tree* at *target*; an existing target is renamed aside first and deleted after."""
    aside = None
    if target.exists():
        aside = Path(tempfile.mkdtemp(prefix=f".update-{target.name}-", dir=root))
        os.replace(target, aside / "tree")
        step("aside")
    # Repair can publish the new record if it sees a tree beside this intent.
    # Move the old tree away first so it can never be mistaken for the new one.
    write_json(_intent(root, target.name), record.to_json())
    os.replace(tree, target)
    if aside is not None:
        shutil.rmtree(aside, ignore_errors=True)


def remove(home: Home, plugin_id: str, *, step: Step = _nothing) -> None:
    """Delete an installed plugin, its record row and its config list entries. Its settings and data
    folder are kept (a reinstall finds them); `hermes plugins remove` says so."""
    with lock(home):
        _remove(home, plugin_id, step)


def _remove(home: Home, plugin_id: str, step: Step) -> None:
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
    requirements.remove(home, target)


def set_lists(home: Home, plugin_id: str, *, enabled: bool | None) -> None:
    """`True`: in `plugins.enabled`, out of `plugins.disabled`. `False`: the reverse. `None`: in neither.
    Only this id's entries change; a list the user never wrote is created only when the id joins it."""
    def change(doc: Document) -> None:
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


def enable(home: Home, plugin_id: str, environ: Mapping[str, str] | None = None) -> None:
    """Turn an installed, usable plugin on (refused, with the reasons, for one that cannot load), preparing
    its Python packages first: they and the config change together or not at all."""
    from hermes.plugins.runtime.host import Plugins, State

    plugins = Plugins.open(home, environ)
    entry = plugins.entry(plugin_id)
    if entry is None:
        raise PluginOpError(f"No plugin named {plugin_id!r}. Run `hermes plugins list` to see installed plugins.")
    if entry.state not in (State.ENABLED, State.NOT_ENABLED, State.DISABLED) or entry.manifest is None:
        raise PluginOpError(f"{plugin_id} cannot be enabled ({entry.state}):\n  " + "\n  ".join(entry.problems))
    try:
        requirements.prepare(entry.manifest, home, plugins.environ)
    except InstallError as error:
        raise PluginOpError(f"{plugin_id} was not enabled: its Python packages could not be prepared ({error}).") \
            from None
    set_lists(home, plugin_id, enabled=True)


def prepare_enabled_ports(home: Home, environ: Mapping[str, str]) -> list[str]:
    """Prepare the Python packages of each enabled port whose pins are unmet, where `main` installed a plugin's
    dependencies by itself (at boot after an update, at gateway start: `left_core_migration`). The user consented
    when they installed or enabled the plugin in `main`; a profile that comes from `main` never ran `hermes plugins
    enable` here. Called at a command's start, never inside a turn. Returns one line per port it prepared or could
    not prepare (that port stays listed with the reason); nothing when there is nothing to do."""
    from hermes.plugins.runtime.host import Plugins

    if not discover.has_any(home) and not discover.enabled_names(home):
        return []
    plugins = Plugins.open(home, environ)
    lines = []
    for entry in plugins.enabled:
        manifest = entry.manifest
        if entry.origin is not discover.Origin.PORT or manifest is None or not requirements.pins(manifest):
            continue
        if not requirements.unmet(manifest, home, plugins.environ):
            continue
        try:
            requirements.prepare(manifest, home, plugins.environ)
        except InstallError as error:
            lines.append(f"Plugin {entry.id}: its Python packages could not be prepared ({error}); it stays off "
                         f"until `hermes plugins enable {entry.id}` succeeds.")
            continue
        lines.append(f"Plugin {entry.id}: prepared its Python packages.")
    return lines


def disable(home: Home, plugin_id: str) -> None:
    from hermes.plugins.runtime.host import Plugins

    if Plugins.open(home).entry(plugin_id) is None:
        raise PluginOpError(f"No plugin named {plugin_id!r}. Run `hermes plugins list` to see installed plugins.")
    set_lists(home, plugin_id, enabled=False)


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
        entry = catalog.find(pin.name, catalog_dir)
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
    restored = _restore_aside(home, names, done)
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


def _restore_aside(home: Home, names: list[str], done: list[str]) -> set[str]:
    root = discover.plugins_root(home)
    restored: set[str] = set()
    for name in names:
        path = root / name
        if not name.startswith(discover.STAGING_PREFIXES) or not path.is_dir():
            continue
        if name.startswith((".remove-", ".update-")) and (path / "tree").is_dir():
            plugin_id = name.split("-", 1)[1].rsplit("-", 1)[0]
            if _safe_id(plugin_id) and not (root / plugin_id).exists():
                intent = _intent(root, plugin_id)
                if name.startswith(".remove-") and intent.is_file():
                    # A pending update written before .update- had its own name.
                    # Keep a hand-installed predecessor recoverable without a record.
                    path = path.rename(path.with_name(name.replace(".remove-", ".update-", 1)))
                if name.startswith(".update-") or plugin_id in records.read(root) or intent.is_file():
                    # If repair itself is interrupted after restoring the old tree, a
                    # second pass must not publish a new record over the old bytes.
                    intent.unlink(missing_ok=True)
                    os.replace(path / "tree", root / plugin_id)
                    restored.add(plugin_id)
                    done.append(f"restored {plugin_id}")
                else:
                    # The removal committed (the record is gone), but the process may have
                    # died before clearing consent. Do not silently enable a future reinstall.
                    set_lists(home, plugin_id, enabled=None)
        shutil.rmtree(path, ignore_errors=True)
        done.append(f"removed {name}")
    return restored
