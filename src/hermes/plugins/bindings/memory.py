"""One enabled memory factory per chosen name, a fresh object for each conversation.

Discovery only reads manifests. The factory and each callback run through the
owning plugin's normal deadline and stuck-worker accounting. In particular,
a failing or timed-out callback cannot satisfy a required checkpoint.
"""

import logging
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes_plugin.memory import MemoryProvider, is_core_memory_provider

from hermes.core.config.store import Config, Unreadable
from hermes.core.config.views import MemorySection
from hermes.plugins.runtime.call import Failed, call
from hermes.plugins.runtime.host import Lists

if TYPE_CHECKING:
    from hermes_plugin import Backend

    from hermes.plugins.runtime.host import Entry, Plugins
    from hermes.plugins.runtime.load import Activation

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class MemorySource:
    plugin: Entry
    backend: Backend


def memory_sources(plugins: Plugins) -> list[MemorySource]:
    """Inactive providers are visible too. Never import one merely to list it."""
    return [MemorySource(entry, backend) for entry in plugins.entries if entry.manifest is not None
            for backend in entry.manifest.backends
            if backend.family == "memory" and not is_core_memory_provider(backend.name)]


def current_config(plugins: Plugins) -> Config:
    """Resolve settings from the local profile. Load its dotenv only for actual references."""
    local = None

    def lookup(name: str) -> str | None:
        nonlocal local
        if local is None:
            plugins.owner.check()
            local = plugins.store.env().resolve(plugins.environ)
            plugins.owner.check()
        return local.get(name, plugins.environ.get(name))

    return plugins.store.load(lookup=lookup)


@dataclass(frozen=True, slots=True)
class MemoryBinding:
    name: str
    provider: MemoryProvider
    activation: Activation
    timeout: float
    plugins: Plugins
    probe: bool

    def invoke[T](self, hook: str, function: Callable[[], T], default: T) -> T:
        try:
            if self.plugins.owner.problem():
                return default
            if hook != "shutdown":
                config = current_config(self.plugins)
                if not Lists.read(config.user).on(self.activation.handle.id):
                    return default
                if not self.probe and config.view(MemorySection).provider != self.name:
                    return default
        except (OSError, Unreadable, ValueError):
            return default

        def invoke_if_current() -> T:
            return default if self.plugins.owner.problem() else function()

        result = call(invoke_if_current, deadline=self.timeout, stuck=self.activation.stuck, name=f"{self.name}:{hook}")
        if isinstance(result, Failed):
            # Neither plugin exceptions nor provider settings belong in user-visible logs.
            log.warning("Memory provider %s failed during %s", self.name, hook)
            return default
        return result

    def available(self) -> bool:
        return self.invoke("is_available", lambda: self.provider.is_available() is True, False)

    def close(self) -> None:
        self.invoke("shutdown", lambda: self.provider.shutdown(), None)


def bind_memory(plugins: Plugins, name: str, settings: Mapping[str, object], *,
                probe: bool = False) -> MemoryBinding | None:
    """Reject ambiguous claims. Only the selected provider sees its own settings."""
    matches = [source for source in memory_sources(plugins) if source.backend.name == name and source.plugin.usable]
    if len(matches) != 1 or plugins.owner.problem():
        return None
    source = matches[0]
    plugin = source.plugin.id
    try:
        config = current_config(plugins)
        if not Lists.read(config.user).on(plugin) or (not probe and config.view(MemorySection).provider != name):
            return None
    except (OSError, Unreadable, ValueError):
        return None
    if plugins.owner.problem():
        return None
    active = plugins.activation(plugin)
    provider = plugins.call(plugin, source.backend.factory, active.handle, deadline=plugins.load_timeout)
    if not isinstance(provider, MemoryProvider):
        return None
    binding = MemoryBinding(name, provider, active, plugins.hook_timeout, plugins, probe)

    def configure() -> bool:
        provider.configure(deepcopy(dict(settings)))
        return provider.name in ("memory", name)

    if binding.invoke("configure", configure, False):
        return binding
    binding.close()
    return None
