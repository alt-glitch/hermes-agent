"""Notify a selected memory backend after a successful, local profile publication."""

import logging
import os
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from hermes_plugin.memory import ProfileDirectory, is_core_memory_provider

from hermes.core.config.store import ConfigStore
from hermes.core.config.views import MemorySection
from hermes.core.home import Home, ProfileId
from hermes.core.profiles.ownership import ProfileOwner, marker
from hermes.plugins.bindings.memory import MemorySource, bind_memory, current_config, memory_sources
from hermes.plugins.runtime.call import Failed, call
from hermes.plugins.runtime.discover import has_any
from hermes.plugins.runtime.host import Plugins

log = logging.getLogger(__name__)


def create_with_memory(target: Home, build: Callable[[Path], None], *, source: Home | None = None) -> Home:
    """Keep the original directory identity through publication. A lost race sends no event."""
    original = None
    local = source is None or not marker(source)

    def prepare(staging: Path) -> None:
        nonlocal original
        original = staging.lstat()
        build(staging)

    home = target.store.create(target.profile, prepare)
    if original is not None and local and (source is None or not marker(source)):
        _notify(home, original, None)
    return home


def notify_memory_renamed(home: Home, original: os.stat_result, previous: ProfileId) -> None:
    if not marker(home.store.home(previous)):
        _notify(home, original, previous)


def _redirected(source: MemorySource) -> bool:
    """Moving the profile may have changed where relative plugin links point."""
    root, manifest = source.plugin.path, source.plugin.manifest
    if root.is_symlink() or root.is_junction() or manifest is None:
        return True
    files = [root / "plugin.toml", root / "__init__.py"]
    for ref in (source.backend.factory, manifest.setup):
        if ref:
            module = root
            for part in ref.module.split("."):
                module = module / part
                files.extend((module.with_suffix(".py"), module / "__init__.py"))
    expected = root.resolve()
    return any(path.resolve() != expected / path.relative_to(root) for path in files)


def _notify(home: Home, original: os.stat_result, previous: ProfileId | None) -> None:
    if isinstance(call(_deliver, home, original, previous), Failed):
        # The directory is already live. Do not leak a provider exception or
        # invite a retry of the entire operation after a callback failure.
        log.warning("Could not notify the memory provider of the profile change.")


def _deliver(home: Home, original: os.stat_result, previous: ProfileId | None) -> None:
    owner = ProfileOwner(home.path, (original.st_dev, original.st_ino))
    folder = home.path / "plugins"
    if owner.problem() or folder.is_symlink() or folder.is_junction() or not has_any(home):
        return
    # The invoker may be a different agent or a shared gateway. Its shell,
    # project and live plugin instances do not belong to the new home.
    store = ConfigStore(home.path)
    raw = store.load(lookup=lambda _: None)
    if is_core_memory_provider(raw.view(MemorySection).provider) or owner.problem():
        return
    with closing(Plugins.open(home, {})) as plugins:
        if plugins.owner != owner or owner.problem():
            return
        config = current_config(plugins)
        name = config.view(MemorySection).provider
        if any(_redirected(source) for source in memory_sources(plugins)
               if source.backend.name == name and source.plugin.usable):
            return
        settings = config.get(("memory", name))
        binding = bind_memory(plugins, name, settings if isinstance(settings, dict) else {})
        if binding is None:
            return
        with closing(binding):
            provider = binding.provider
            path = ProfileDirectory(os.fspath(home.path))
            if previous is None:
                binding.invoke("on_profile_created", lambda: provider.on_profile_created(
                    home.profile.name, path), None)
            else:
                binding.invoke("on_profile_renamed", lambda: provider.on_profile_renamed(
                    previous.name, home.profile.name, path), None)
