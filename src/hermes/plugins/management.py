"""Review, enable and configure profile plugins without importing plugin code."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.core.config import layers
from hermes.core.config.store import ConfigStore
from hermes.plugins.installation import fetch, ops
from hermes.plugins.installation.catalog import offers
from hermes.plugins.installation.ops import Changed, PluginOpError, lock
from hermes.plugins.installation.records import CatalogPin
from hermes.plugins.runtime.handle import secret_setting_env, setting_value, settings_path
from hermes.plugins.runtime.host import Entry, Plugins, State
from hermes.plugins.scope import left_out

if TYPE_CHECKING:
    from pathlib import Path

    from hermes_plugin import Manifest

    from hermes.core.config.yaml import Document
    from hermes.core.home import Home

__all__ = ["Changed", "PluginOpError", "Review", "configure", "enable", "inspect", "install", "installed", "offers",
           "remove", "secret_setting_env", "setting_value"]


@dataclass(frozen=True, slots=True)
class Review:
    id: str
    manifest: Manifest | None
    source: str
    revision: str
    state: State
    problems: tuple[str, ...]
    stored: Mapping[str, object]

    @property
    def compatible(self) -> bool:
        return self.manifest is not None and not self.problems


def _review(entry: Entry, user: Mapping[str, object]) -> Review:
    problems = entry.problems
    revision = entry.record.revision if entry.record else ""
    if entry.manifest is not None:
        try:
            revision = "sha256:" + fetch.digest(entry.path)
        except (OSError, fetch.FetchError) as error:
            problems += (f"Cannot read the installed plugin: {error}",)
    stored = layers.get(user, *settings_path(entry.manifest)) if entry.manifest else {}
    return Review(entry.id, entry.manifest, entry.source, revision, entry.state, problems,
                  stored if isinstance(stored, Mapping) else {})


def installed(home: Home) -> tuple[Review, ...]:
    plugins = Plugins.open(home)
    user = plugins.store.user()
    return tuple(_review(entry, user) for entry in plugins.entries)


def _current(home: Home, name: str, revision: str | None = None) -> Review:
    plugins = Plugins.open(home)
    entry = plugins.entry(name)
    if entry is None:
        raise PluginOpError(f"No plugin named {name!r} is installed.")
    review = _review(entry, plugins.store.user())
    if revision is not None and revision != review.revision:
        raise Changed(f"{name} changed. Review the new plugin before proceeding.")
    return review


def _resolve(identifier: str, ref: str) -> tuple[fetch.Source, CatalogPin | None]:
    """A catalog name this version leaves out is refused in its plain sentence before anything is fetched (as
    `hermes plugins install` refuses it)."""
    if reason := left_out(identifier.removeprefix("catalog:")):
        raise PluginOpError(reason)
    return ops.resolve(identifier, ref=ref)


def inspect(identifier: str, ref: str) -> Review:
    source, _ = _resolve(identifier, ref)
    manifest, revision = ops.inspect(source)
    return Review(manifest.id, manifest, source.location, revision, State.NOT_ENABLED, (), {})


def install(home: Home, identifier: str, ref: str, revision: str, enabled: bool) -> Review:
    source, pin = _resolve(identifier, ref)

    def confirm(manifest: Manifest, tree: Path) -> bool:
        # Provider plugins normally load on installation. An explicit choice to keep this
        # install disabled must take effect before its directory becomes visible.
        if not enabled:
            ops.set_lists(home, manifest.id, enabled=False)
        return True

    with lock(home):
        done = ops.install(home, source, reviewed=revision, pinned=bool(source.revision), catalog=pin, confirm=confirm)
        if enabled:
            ops.enable(home, done.id)
        return _current(home, done.id)


def enable(home: Home, name: str, revision: str, enabled: bool) -> Review:
    with lock(home):
        current = _current(home, name, revision)
        if enabled:
            if not current.compatible:
                raise PluginOpError(". ".join(current.problems))
            ops.enable(home, name)
        else:
            ops.disable(home, name)
        return _current(home, name)


def configure(home: Home, name: str, values: Mapping[str, object]) -> Review:
    """Validate the entire edit before changing any option. Secrets have their own store."""
    if not values:
        raise PluginOpError("Choose at least one setting to change.")
    with lock(home):
        current = _current(home, name)
        if current.manifest is None:
            raise PluginOpError(f"{name} has no readable manifest.")
        settings = {s.key: s for s in current.manifest.settings}
        section = settings_path(current.manifest)
        for key, value in values.items():
            setting = settings.get(key)
            if setting is None:
                raise PluginOpError(f"{name} has no setting {key!r}.")
            if setting.type == "secret":
                raise PluginOpError(f"Save {key!r} as a secret in .env.")
            if value is not None and not setting.accepts(value):
                raise PluginOpError(f"Invalid {setting.type} or unsupported choice for {key!r}.")

        def write(doc: Document) -> None:
            for key, value in values.items():
                path = (*section, key)
                if value is None:
                    doc.delete(path)
                else:
                    doc.set(path, value)

        ConfigStore(home.path).update(write)
        return _current(home, name)


def remove(home: Home, name: str, revision: str) -> None:
    with lock(home):
        _current(home, name, revision)
        ops.remove(home, name)
