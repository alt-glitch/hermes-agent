"""One enabled memory factory per chosen name, a fresh object for each conversation.

Discovery only reads manifests. The factory and each callback run through the
owning plugin's normal deadline and stuck-worker accounting. In particular,
a failing or timed-out callback cannot satisfy a required checkpoint.
"""

import enum
import logging
import threading
import weakref
from collections.abc import Callable, Mapping
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes_plugin.memory import MemoryProvider, is_core_memory_provider

from hermes.core.config.store import Config, Unreadable
from hermes.core.config.views import MemorySection
from hermes.core.profiles.ownership import marker
from hermes.plugins.runtime.call import Failed, call
from hermes.plugins.runtime.host import Lists, Plugins

if TYPE_CHECKING:
    from hermes_plugin import Backend

    from hermes.core.home import Home
    from hermes.core.profiles.ownership import ProfileOwner
    from hermes.plugins.runtime.host import Entry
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


class MemoryState(enum.Enum):
    """Where a memory provider plugin stands for one profile."""

    LEGACY = "not loaded by this build"
    INACTIVE = "not selected"
    DISABLED = "disabled"
    REMOTE = "runs elsewhere"
    FAILED = "could not load"
    AVAILABLE = "available"
    UNAVAILABLE = "not available"


@dataclass(frozen=True, slots=True)
class MemoryBackend:
    name: str
    folder: Path
    state: MemoryState = MemoryState.LEGACY
    hint: str = ""


def memory_backends(home: Home, environ: Mapping[str, str], cwd: Path, config: Config,
                    selected: str) -> list[MemoryBackend]:
    """Every memory backend a manifest declares, with its state. Only the selected backend is
    initialized (to ask whether it is available), then closed before returning."""
    found: list[MemoryBackend] = []
    with closing(Plugins.open(home, environ, cwd=cwd)) as plugins:
        for source in memory_sources(plugins):
            entry, name = source.plugin, source.backend.name
            hint = "no setup needed"
            if entry.manifest:
                if entry.manifest.secrets:
                    hint = "requires API key"
                elif entry.manifest.settings:
                    hint = "local"
            if not entry.usable:
                state = MemoryState.DISABLED
                hint = f"enable with hermes plugins enable {entry.id}"
            elif marker(home):
                state = MemoryState.REMOTE
            elif name != selected:
                state = MemoryState.INACTIVE
            else:
                own = config.get(("memory", name))
                binding = bind_memory(plugins, name, own if isinstance(own, dict) else {}, probe=True)
                if binding is None:
                    state = MemoryState.FAILED
                else:
                    with closing(binding):
                        state = MemoryState.AVAILABLE if binding.available() else MemoryState.UNAVAILABLE
            found.append(MemoryBackend(name, entry.path, state, hint))
    return found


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


@dataclass(slots=True)
class _Claim:
    provider: weakref.ReferenceType[MemoryProvider]
    owner: ProfileOwner
    active: weakref.ReferenceType[MemoryBinding] | None
    closing: bool = False
    running: int = 0


class _Claims:
    """Which binding uses each provider object in this process: a factory may hand the same object to several
    conversations (or profiles, for a shipped port's shared module), and only one may use it at a time. Keyed by
    the object's id, never its own __hash__ or __eq__; an entry goes with its object. The process's one instance
    owns the table (as `runtime.shared` owns the shared `Plugins`)."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self._table: dict[int, _Claim] = {}

    def claim(self, binding: MemoryBinding) -> bool:
        key = id(binding.provider)

        def forget(dead: weakref.ReferenceType[MemoryProvider]) -> None:
            with self.lock:
                if (old := self._table.get(key)) and old.provider is dead:
                    del self._table[key]

        with self.lock:
            existing = self._table.get(key)
            if (existing and existing.provider() is binding.provider
                    and (existing.owner != binding.plugins.owner or existing.running
                         or (existing.active and existing.active() is not None))):
                return False
            self._table[key] = _Claim(weakref.ref(binding.provider, forget), binding.plugins.owner,
                                      weakref.ref(binding))
        return True

    def current(self, binding: MemoryBinding) -> _Claim | None:
        """Called under `lock`. A closed binding cannot consume a subsequent claim."""
        claim = self._table.get(id(binding.provider))
        return claim if claim and claim.active and claim.active() is binding else None


CLAIMS = _Claims()


@dataclass(frozen=True, slots=True, weakref_slot=True)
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
            with CLAIMS.lock:
                claim = CLAIMS.current(self)
                if claim is None or (claim.closing and hook != "shutdown"):
                    return default
                claim.running += 1
            try:
                return default if self.plugins.owner.problem() else function()
            finally:
                with CLAIMS.lock:
                    claim.running -= 1

        result = call(invoke_if_current, deadline=self.timeout, stuck=self.activation.stuck, name=f"{self.name}:{hook}")
        if isinstance(result, Failed):
            # Neither plugin exceptions nor provider settings belong in user-visible logs.
            log.warning("Memory provider %s failed during %s", self.name, hook)
            return default
        return result

    def available(self) -> bool:
        return self.invoke("is_available", lambda: self.provider.is_available() is True, False)

    def close(self) -> None:
        with CLAIMS.lock:
            claim = CLAIMS.current(self)
            if claim is None or claim.closing:
                return
            claim.closing = True
        try:
            self.invoke("shutdown", lambda: self.provider.shutdown(), None)
        finally:
            # A timed-out callback retains its running count until it exits.
            with CLAIMS.lock:
                claim.active = None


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
    # Accept real SDK instances (weak-referenceable), not proxies supplying
    # their own __class__ attribute on the unbounded host thread.
    if not issubclass(type(provider), MemoryProvider):
        return None
    binding = MemoryBinding(name, provider, active, plugins.hook_timeout, plugins, probe)
    if not CLAIMS.claim(binding):
        return None

    def configure() -> bool:
        provider.configure(deepcopy(dict(settings)))
        return provider.name in ("memory", name)

    configured = False
    try:
        configured = binding.invoke("configure", configure, False)
        return binding if configured else None
    finally:
        if not configured:
            binding.close()
