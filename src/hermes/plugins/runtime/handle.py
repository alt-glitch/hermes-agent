"""`PluginHandle`: the `hermes_plugin.Plugin` a plugin's code is handed, for one plugin in one profile.

It reads the profile through values it was given (home, environment, collaborators), never through
globals, so one gateway process serving several profiles hands each its own handle.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable, Mapping
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from hermes_plugin import Completion, Manifest, NoModel, PluginError, Setting

from hermes.core.scalars import parse_bool
from hermes.plugins.runtime.call import Failed, call

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.plugins.runtime.sessions import StoredSessions

log = logging.getLogger(__name__)
DATA_DIR = "plugin-data"


class Emit(Protocol):
    """Deliver a plugin event to the clients showing a session (the RPC server's, when one runs)."""

    def __call__(self, session_id: str, plugin: str, event: str, payload: Mapping[str, Any]) -> bool: ...


class Complete(Protocol):
    """One side-task model call for a plugin (wired by the surface that has a model route)."""

    def __call__(self, task: str, system: str, user: str, *, json: bool, max_tokens: int | None,
                 timeout: float | None) -> Completion: ...


def settings_path(plugin_id: str) -> tuple[str, ...]:
    """Where a plugin's settings live in `config.yaml` (`main`'s layout, so users keep their values)."""
    return ("plugins", "entries", plugin_id, "settings")


def secret_setting_env(plugin_id: str, setting: Setting) -> str:
    return setting.env or f"HERMES_PLUGIN_{plugin_id}_{setting.key}".upper().replace("-", "_")


class PluginHandle:
    def __init__(self, home: Home, manifest: Manifest, root: Path, environ: Mapping[str, str], *,
                 user_config: Callable[[], Mapping[str, Any]], dotenv: Callable[[], Mapping[str, str]],
                 emit: Emit | None = None, complete: Complete | None = None) -> None:
        self._home, self._manifest, self._root, self._environ = home, manifest, root, environ
        self._user_config, self._dotenv = user_config, dotenv
        self._emit, self._complete = emit, complete
        self._closers: list[Callable[[], None]] = []

    @property
    def id(self) -> str:
        return self._manifest.id

    @property
    def version(self) -> str:
        return self._manifest.version

    @property
    def root(self) -> Path:
        return self._root

    @property
    def profile(self) -> str:
        return self._home.profile.name

    @property
    def manifest(self) -> Manifest:
        return self._manifest

    @property
    def data_dir(self) -> Path:
        path = self._home.path / DATA_DIR / self.id
        path.mkdir(parents=True, exist_ok=True)
        return path

    @cached_property
    def log(self) -> logging.Logger:
        return logging.getLogger(f"hermes.plugins.{self.id}")

    @cached_property
    def sessions(self) -> StoredSessions:
        from hermes.plugins.runtime.sessions import StoredSessions

        return StoredSessions(self._home.path)

    @property
    def settings(self) -> Mapping[str, Any]:
        stored = _at(self._user_config(), settings_path(self.id))
        stored = stored if isinstance(stored, dict) else {}
        out: dict[str, Any] = {}
        for setting in self._manifest.settings:
            if setting.type == "secret":
                out[setting.key] = self._lookup(secret_setting_env(self.id, setting)) or setting.default
                continue
            out[setting.key] = _typed(setting, stored.get(setting.key), self._lookup(setting.env) if setting.env
                                      else None)
        return out

    def _lookup(self, name: str) -> str | None:
        value = self._dotenv().get(name)
        if value is None:
            value = self._environ.get(name)
        return value or None

    def secret(self, name: str) -> str | None:
        declared = {s.name for s in self._manifest.secrets} | {
            secret_setting_env(self.id, s) for s in self._manifest.settings if s.type == "secret"}
        if name not in declared:
            raise PluginError(f"plugin {self.id} asked for the secret {name}, which its plugin.toml does not declare")
        return self._lookup(name)

    def auth_state(self, name: str) -> Mapping[str, Any] | None:
        from hermes.model.credentials import AuthStore

        state = AuthStore.at(self._home.path).read().provider_state(self._auth_name(name))
        return _thaw(state) if isinstance(state, Mapping) else None

    def set_auth_state(self, name: str, state: Mapping[str, Any] | None) -> None:
        from hermes.model.credentials import AuthStore

        key = self._auth_name(name)
        value = dict(state) if state is not None else None

        def change(document: dict[str, Any]) -> None:
            providers = document.setdefault("providers", {})
            if not isinstance(providers, dict):
                raise PluginError("auth.json holds no providers table this build can change")
            if value is None:
                providers.pop(key, None)
            else:
                providers[key] = value

        AuthStore.at(self._home.path).transact(change)

    def _auth_name(self, name: str) -> str:
        """*name*, when the manifest declares it and no provider of Hermes' own signs in under it (a plugin never
        reads or writes another provider's sign-in: `main`'s 4070f011a2)."""
        from hermes.model import catalog
        from hermes.model.credentials import SPECS

        if name not in self._manifest.auth:
            raise PluginError(f"plugin {self.id} asked for the sign-in state {name!r}, which its plugin.toml does "
                              "not declare in [plugin] auth")
        if name in catalog().providers or name in SPECS:
            raise PluginError(f"plugin {self.id} may not use {name!r}: it is the sign-in of Hermes' own provider")
        return name

    def set_setting(self, key: str, value: Any) -> None:
        from hermes.core.config.store import ConfigStore

        setting = next((s for s in self._manifest.settings if s.key == key), None)
        if setting is None:
            raise PluginError(f"plugin {self.id} has no setting {key!r} in its plugin.toml")
        store = ConfigStore(self._home.path)
        if setting.type == "secret":
            if not isinstance(value, str):
                raise PluginError(f"setting {key} is a secret: a string")
            store.set_secret(secret_setting_env(self.id, setting), value)
            return
        if not _fits(setting.type, value):
            raise PluginError(f"setting {key} takes a {setting.type}, not {value!r}")
        store.set((*settings_path(self.id), key), value)

    def emit(self, session_id: str, event: str, payload: Mapping[str, Any]) -> bool:
        if event not in self._manifest.events:
            raise PluginError(f"plugin {self.id} emitted {event!r}, which its plugin.toml does not declare in events")
        if self._emit is None or not session_id:
            return False
        result = call(self._emit, session_id, self.id, event, dict(payload), name=f"{self.id}:emit")
        return result is True

    def complete(self, task: str, system: str, user: str, *, json: bool = False, max_tokens: int | None = None,
                 timeout: float | None = None) -> Completion:
        if task not in {t.name for t in self._manifest.tasks}:
            raise PluginError(f"plugin {self.id} asked for the side task {task!r}, which its plugin.toml does not "
                              "declare")
        if self._complete is None:
            raise NoModel(f"no model is available to plugin {self.id} in this process")
        return self._complete(task, system, user, json=json, max_tokens=max_tokens, timeout=timeout)

    def redact(self, text: str) -> str:
        from hermes.core.redact import Mode, Redactor

        return str(Redactor().redact(text, Mode(force=True))) if text else text

    def program(self, name: str) -> Path | None:
        try:
            import pm

            tool = pm.find_tool(pm.Layout.resolve({**self._environ, "HERMES_HOME": str(self._home.path)}), name)
            if tool is not None and tool.binary:
                return Path(tool.binary)
        except Exception:
            log.debug("pm has no %s for plugin %s", name, self.id, exc_info=True)
        found = shutil.which(name)
        return Path(found) if found else None

    def on_close(self, callback: Callable[[], None]) -> None:
        self._closers.append(callback)

    def close(self) -> None:
        """Run every `on_close` callback, newest first; one that fails is logged and the rest still run."""
        while self._closers:
            closer = self._closers.pop()
            result = call(closer, deadline=10.0, name=f"{self.id}:close")
            if isinstance(result, Failed):
                self.log.warning("plugin %s: a close callback failed: %s", self.id, result.reason)


def _thaw(value: Any) -> Any:
    """A store snapshot's frozen value as plain JSON values (dicts and lists) a plugin may change."""
    if isinstance(value, Mapping):
        return {str(k): _thaw(v) for k, v in value.items()}
    if isinstance(value, tuple | list):
        return [_thaw(v) for v in value]
    return value


def _at(tree: Any, path: tuple[str, ...]) -> Any:
    for part in path:
        if not isinstance(tree, dict):
            return None
        tree = tree.get(part)
    return tree


def _typed(setting: Setting, stored: Any, from_env: str | None) -> Any:
    """The setting's value: what the user stored when it has the declared type, else its variable, else its
    default. A value of the wrong type is ignored rather than handed to the plugin."""
    if stored is not None and _fits(setting.type, stored):
        return stored
    if from_env is not None:
        parsed = _parse(setting.type, from_env)
        if parsed is not None:
            return parsed
    return setting.default


def _fits(kind: str, value: Any) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, list)


def _parse(kind: str, raw: str) -> Any:
    if kind == "string":
        return raw
    if kind == "boolean":
        return parse_bool(raw)
    if kind in ("integer", "number"):
        try:
            return int(raw.strip()) if kind == "integer" else float(raw.strip())
        except ValueError:
            return None
    return [part.strip() for part in raw.split(",") if part.strip()]
