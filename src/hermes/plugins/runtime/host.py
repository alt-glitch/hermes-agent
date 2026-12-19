"""`Plugins`: one profile's plugins in this process.

`Plugins.open` reads what is on disk and in `config.yaml` (manifests, install records, the on/off
lists) and imports nothing. Each enabled plugin gets an `Activation`, loaded the first time one of its
handlers is called. Surfaces ask for contributions (`tool_specs`, `prompt_sections`, `hooks`, ...) from
the binding modules, which turn declarations into rows of Hermes' own registries.
"""

import enum
import functools
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.config.store import ConfigStore
from hermes.core.ids import SessionId
from hermes.core.profiles.ownership import ProfileOwner
from hermes.plugins.installation import records as _records
from hermes.plugins.installation.records import Record
from hermes.plugins.runtime import discover
from hermes.plugins.runtime.discover import Found, Origin
from hermes.plugins.scope import plugin_id

if TYPE_CHECKING:
    from hermes_plugin import Manifest

    from hermes.core.home import Home
    from hermes.plugins.bindings.hooks import Hooks
    from hermes.plugins.runtime.handle import Complete, Emit
    from hermes.plugins.runtime.load import Activation


class State(enum.StrEnum):
    ENABLED = "enabled"
    NOT_ENABLED = "not enabled"
    DISABLED = "disabled"
    INVALID = "invalid"
    PREVIOUS_API = "previous API"
    NEWER_API = "needs newer Hermes"
    LEFT_OUT = "not in this version"


@dataclass(frozen=True, slots=True)
class Entry:
    """A discovered plugin and what Hermes makes of it. `problems` says why it is not usable (or what it
    declares that cannot be offered)."""

    id: str
    path: Path
    origin: Origin
    manifest: Manifest | None
    state: State
    problems: tuple[str, ...]
    record: Record | None

    @property
    def source(self) -> str:
        record = self.record
        if self.origin.value == "project":
            return "project"
        if self.origin.value == "port":
            return "port shipped with Hermes"
        if self.origin.value == "bundled":
            return "bundled"
        if record is None:
            return "user"
        if record.catalog is not None:
            return f"catalog:{record.catalog.tier}@{record.revision[:8]}"
        if record.source.startswith(("https://", "file://")):
            return f"git{' pinned' if record.pinned else ''}@{record.revision[:8]}"
        return "path"

    @property
    def usable(self) -> bool:
        return self.state is State.ENABLED and self.manifest is not None


@dataclass(frozen=True, slots=True)
class Lists:
    """`plugins.enabled` and `plugins.disabled` as the user wrote them; disabled wins (`main`'s rule)."""

    enabled: tuple[str, ...]
    disabled: tuple[str, ...]

    @classmethod
    def read(cls, user: Mapping[str, Any]) -> Lists:
        section = user.get("plugins")
        section = section if isinstance(section, dict) else {}
        return cls(_names(section.get("enabled")), _names(section.get("disabled")))

    def on(self, plugin_id: str) -> bool:
        return plugin_id in self.enabled and plugin_id not in self.disabled


def _names(raw: Any) -> tuple[str, ...]:
    """The list's names; `main`'s core-era keys read as the plugin they became (`google_meet` -> `google-meet`)."""
    return tuple(plugin_id(v) for v in raw if isinstance(v, str)) if isinstance(raw, list) else ()


# The backend families this build lets a plugin provide (the SDK names four; each opens when its owner binds it).
BOUND_FAMILIES = frozenset({"memory", "delegation", "terminal", "browser_page"})


def unbound_backends(manifest: Manifest) -> tuple[str, ...]:
    """Why the plugin's `[[backend]]` declarations cannot be served here (the SDK's rule: refused, with the
    reason, rather than loaded with a backend nobody can pick)."""
    return tuple(f"backend {b.name!r} ({b.family}): this Hermes lets plugins provide only "
                 f"{', '.join(sorted(BOUND_FAMILIES))} backends so far" for b in manifest.backends
                 if b.family not in BOUND_FAMILIES)


def state_of(found: Found, lists: Lists) -> tuple[State, tuple[str, ...]]:
    from hermes_plugin import API_VERSION

    if found.left_out:
        return State.LEFT_OUT, found.problems
    if found.previous_api:
        return State.PREVIOUS_API, found.problems
    if found.manifest is None or found.problems:
        return State.INVALID, found.problems
    if not API_VERSION.loads(found.manifest.api):
        return State.NEWER_API, (f"needs plugin API {found.manifest.api}; this Hermes offers {API_VERSION}: "
                                 "update Hermes",)
    if unbound := unbound_backends(found.manifest):
        return State.INVALID, unbound
    if found.id in lists.disabled:
        return State.DISABLED, ()
    # A plugin that only adds model providers is on while installed, as in `main` (its `kind: model-provider`
    # loads without a `plugins.enabled` entry): choosing its provider in `model.provider` is the opt-in.
    provider_only = set(found.manifest.contributions()) == {"model providers"}
    return (State.ENABLED if found.id in lists.enabled or provider_only else State.NOT_ENABLED), ()


class Rebuilds:
    """Sessions whose tools a command asked to rebuild at their next turn. One per profile per process: the
    process's shared `Plugins` hands it on when a config change replaces it (`runtime.shared`)."""

    def __init__(self) -> None:
        self._sessions: set[SessionId] = set()
        self._lock = threading.Lock()

    def add(self, session: SessionId) -> None:
        with self._lock:
            self._sessions.add(session)

    def take(self, session: SessionId) -> bool:
        with self._lock:
            found = session in self._sessions
            self._sessions.discard(session)
            return found


class Plugins:
    def __init__(self, home: Home, environ: Mapping[str, str], entries: tuple[Entry, ...], store: ConfigStore,
                 *, owner: ProfileOwner, emit: Emit | None = None, complete: Complete | None = None,
                 load_timeout: float = 10.0,
                 hook_timeout: float = 30.0) -> None:
        self.home, self.environ, self.entries, self.store = home, environ, entries, store
        self.owner = owner
        self.emit, self.complete = emit, complete
        self.load_timeout, self.hook_timeout = load_timeout, hook_timeout
        self._activations: dict[str, Activation] = {}
        self._hooks: Hooks | None = None
        self.rebuilds = Rebuilds()

    @classmethod
    def open(cls, home: Home, environ: Mapping[str, str] | None = None, *, cwd: Path | None = None,
             emit: Emit | None = None, complete: Complete | None = None) -> Plugins:
        environ = dict(os.environ if environ is None else environ)
        owner = ProfileOwner.bind(home.path)
        store = ConfigStore(home.path)
        user = store.user()
        lists = Lists.read(user)
        records = _records.read(discover.plugins_root(home))
        entries = []
        for found in discover.scan(home, environ, cwd):
            state, problems = state_of(found, lists)
            entries.append(Entry(found.id, found.path, found.origin, found.manifest, state, problems,
                                 records.get(found.id)))
        section = user.get("plugins")
        section = section if isinstance(section, dict) else {}
        return cls(home, environ, tuple(entries), store, owner=owner, emit=emit, complete=complete,
                   load_timeout=_seconds(section.get("load_timeout_seconds"), 10.0),
                   hook_timeout=_seconds(section.get("hook_callback_timeout"), 30.0))

    @cached_property
    def enabled(self) -> tuple[Entry, ...]:
        return tuple(e for e in self.entries if e.usable)

    def entry(self, plugin_id: str) -> Entry | None:
        return next((e for e in self.entries if e.id == plugin_id), None)

    def activation(self, plugin_id: str) -> Activation:
        """The plugin's activation in this process (made on first ask; loaded on first use)."""
        from hermes.plugins.runtime.handle import PluginHandle
        from hermes.plugins.runtime.load import Activation

        if plugin_id not in self._activations:
            entry = self.entry(plugin_id)
            if entry is None or entry.manifest is None or not entry.usable:
                raise KeyError(plugin_id)
            if self.complete is None:  # made on first activation: a session whose plugins never run pays nothing
                from hermes.plugins.runtime.complete import SideTasks

                self.complete = SideTasks(self.home, self.environ)
            from hermes.plugins.runtime.backends import HostBackends

            handle = PluginHandle(self.home, entry.manifest, entry.path, self.environ, user_config=self._user_config,
                                  backends=HostBackends(self, entry.manifest),
                                  dotenv=self._dotenv, emit=self._emit, complete=self.complete)
            self._activations[plugin_id] = Activation(handle, self.home, self.environ, load_timeout=self.load_timeout)
        return self._activations[plugin_id]

    def _emit(self, session_id: str, plugin: str, event: str, payload: Mapping[str, Any]) -> bool:
        """Through whatever delivers events in this process now (the RPC server attaches one when it serves)."""
        return bool(self.emit(session_id, plugin, event, payload)) if self.emit is not None else False

    def _user_config(self) -> Mapping[str, object]:
        self.owner.check()
        values = self.store.user()
        self.owner.check()
        return values

    def _dotenv(self) -> Mapping[str, str]:
        self.owner.check()
        values = self.store.env().raw
        self.owner.check()
        return values

    def call(self, plugin_id: str, ref: Any, *args: Any, deadline: float | None = None,
             keywords: Mapping[str, object] | None = None) -> Any:
        """Call the plugin code *ref* names through the one boundary: the value, or `Failed`. *keywords* are
        passed by name (a protocol's keyword-only arguments)."""
        from hermes.plugins.runtime.call import Failed, call
        from hermes.plugins.runtime.load import Unavailable

        activation = self.activation(plugin_id)
        try:
            fn = activation.resolve(ref)
        except Unavailable as missing:
            return Failed(f"{missing.stage}: {missing.reason}")
        if keywords:
            fn = functools.partial(fn, **keywords)
        return call(fn, *args, deadline=deadline, stuck=activation.stuck, name=f"{plugin_id}:{ref}")

    def request_rebuild(self, session: SessionId) -> None:
        """A command (`plugin.backends.select(..., now=call)`) asks for *session*'s tools to be rebuilt at its
        next turn; the session takes the request then (`take_rebuild`)."""
        self.rebuilds.add(session)

    def take_rebuild(self, session: SessionId) -> bool:
        return self.rebuilds.take(session)

    @cached_property
    def any_hooks(self) -> bool:
        """Whether an enabled plugin declares a hook (no dispatcher, and no event classes, otherwise)."""
        return any(entry.manifest is not None and entry.manifest.hooks for entry in self.enabled)

    def hooks(self) -> Hooks:
        """The profile's hook dispatcher (made once)."""
        from hermes.plugins.bindings.hooks import Hooks

        if self._hooks is None:
            self._hooks = Hooks(self)
        return self._hooks

    def close(self) -> None:
        if self._hooks is not None:
            self._hooks.close()
        for activation in reversed(list(self._activations.values())):
            activation.close()

    def each_enabled(self, pick: Callable[[Manifest], tuple[Any, ...]]) -> list[tuple[Entry, Any]]:
        """(entry, item) for every item *pick* finds in an enabled plugin's manifest, in plugin order."""
        out = []
        for entry in self.enabled:
            assert entry.manifest is not None
            out.extend((entry, item) for item in pick(entry.manifest))
        return out


def _seconds(raw: Any, default: float) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and 0 <= raw <= 600:
        return float(raw)
    return default
