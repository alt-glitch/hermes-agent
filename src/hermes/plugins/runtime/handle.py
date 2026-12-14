"""`PluginHandle`: the `hermes_plugin.Plugin` a plugin's code is handed, for one plugin in one profile.

It reads the profile through values it was given (home, environment, collaborators), never through
globals, so one gateway process serving several profiles hands each its own handle.
"""

import hashlib
import logging
import os
import shutil
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from hermes_plugin import (
    Backends,
    ChildPython,
    Completion,
    JsonValue,
    Manifest,
    ModelFacts,
    NoModel,
    PluginError,
    Profiles,
    Setting,
    SettingError,
    UrlRefusal,
    UrlVerdict,
)

from hermes.core.paths import expand_user
from hermes.core.scalars import FALSE_WORDS, TRUE_WORDS
from hermes.plugins.runtime.call import Failed, call

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.plugins.runtime.sessions import StoredSessions

log = logging.getLogger(__name__)
DATA_DIR = "plugin-data"
# Hermes' cache folders a plugin may write (`cache_dir`): what generation tools make, what a MEDIA line may name
# (core/media_delivery.py's trusted caches), and the page text a browser keeps for the agent (`main`'s cache/web).
CACHE_KINDS = ("generated/audio", "generated/images", "generated/videos", "screenshots", "images", "audio", "videos",
               "documents", "web")


class Emit(Protocol):
    """Deliver a plugin event to the clients showing a session (the RPC server's, when one runs)."""

    def __call__(self, session_id: str, plugin: str, event: str, payload: Mapping[str, Any]) -> bool: ...


class Complete(Protocol):
    """One side-task model call for a plugin (wired by the surface that has a model route). *timeout* and
    *temperature* are the plugin's defaults, under `auxiliary.<task>` and then `auxiliary.<inherit>`."""

    def __call__(self, task: str, system: str, user: str, *, json: bool, max_tokens: int | None,
                 timeout: float | None, temperature: float | None = None, images: Sequence[tuple[str, bytes]] = (),
                 inherit: str = "") -> Completion: ...


def data_folder(home: Path, plugin: str) -> Path:
    """`<home>/plugin-data/<id>/`, or the folder `main` kept the same plugin's data in when only that one exists.

    `main` named every plugin's folder `agent-plugin-<slug>-<sha256(id)[:8]>` (`PluginState`,
    `_portable_data_namespace`). A port standing in for that plugin opens it in place, so an upgraded profile
    keeps its library and jobs and `main` still finds them; nothing is moved."""
    root = home / DATA_DIR
    path = root / plugin
    if not path.is_dir() and (previous := root / previous_data_name(plugin)).is_dir():
        return previous
    return path


def previous_data_name(plugin: str) -> str:
    """`main`'s `plugin-data` folder name for the plugin id *plugin* (hermes_cli/plugins_manifest.py
    `_portable_data_namespace`)."""
    slug = "".join(c if c.isascii() and (c.isalnum() or c in "_-") else "-" for c in plugin.lower()).strip("-_")
    return f"agent-plugin-{slug or 'plugin'}-{hashlib.sha256(plugin.encode()).hexdigest()[:8]}"


def settings_path(manifest: Manifest) -> tuple[str, ...]:
    """Where a plugin's settings live in `config.yaml` (`main`'s layout, so users keep their values)."""
    return ("plugins", "entries", manifest.id, "settings")


def secret_setting_env(manifest: Manifest, setting: Setting) -> str:
    return setting.env or f"HERMES_PLUGIN_{manifest.id}_{setting.key}".upper().replace("-", "_")


class PluginHandle:
    def __init__(self, home: Home, manifest: Manifest, root: Path, environ: Mapping[str, str], *,
                 user_config: Callable[[], Mapping[str, Any]], dotenv: Callable[[], Mapping[str, str]],
                 emit: Emit | None = None, complete: Complete | None = None,
                 backends: Backends | None = None) -> None:
        self._home, self._manifest, self._root, self._environ = home, manifest, root, environ
        self._backends = backends
        self._state: object = None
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
        path = data_folder(self._home.path, self.id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def home(self) -> Path:
        return self._home.path

    def cache_dir(self, kind: str) -> Path:
        if kind not in CACHE_KINDS:
            raise PluginError(f"plugin {self.id} asked for the cache folder {kind!r}; Hermes' are "
                              f"{', '.join(CACHE_KINDS)}")
        return self._home.mkdir("cache", *kind.split("/"))

    @cached_property
    def log(self) -> logging.Logger:
        return logging.getLogger(f"hermes.plugins.{self.id}")

    @cached_property
    def sessions(self) -> StoredSessions:
        from hermes.plugins.runtime.sessions import StoredSessions

        return StoredSessions(self._home.path)

    @property
    def settings(self) -> Mapping[str, Any]:
        user = self._user_config()
        stored = _at(user, settings_path(self.manifest))
        stored = stored if isinstance(stored, dict) else {}
        out: dict[str, object] = {}
        refused: dict[str, SettingError] = {}
        own = ".".join(settings_path(self.manifest))
        for setting in self._manifest.settings:
            if setting.type == "secret":
                out[setting.key] = self._lookup(secret_setting_env(self.manifest, setting)) or setting.default
                continue
            fallback = _at(user, tuple(setting.config.split("."))) if setting.config else None
            value = resolve_setting(setting, (f"{own}.{setting.key}", stored.get(setting.key)),
                                    (setting.config, fallback), self._lookup(setting.env) if setting.env else None)
            if isinstance(value, SettingError):
                refused[setting.key] = value
            else:
                out[setting.key] = value
        return Settings(out, refused)

    def _lookup(self, name: str) -> str | None:
        value = self._dotenv().get(name)
        if value is None:
            value = self._environ.get(name)
        return value or None

    def secret(self, name: str) -> str | None:
        declared = {s.name for s in self._manifest.secrets} | {
            secret_setting_env(self.manifest, s) for s in self._manifest.settings if s.type == "secret"}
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
            store.set_secret(secret_setting_env(self.manifest, setting), value)
            return
        if not setting.accepts(value):
            raise PluginError(f"setting {key} takes a {setting.type}, not {value!r}")
        store.set((*settings_path(self.manifest), key), value)

    def emit(self, session_id: str, event: str, payload: Mapping[str, Any]) -> bool:
        if event not in self._manifest.events:
            raise PluginError(f"plugin {self.id} emitted {event!r}, which its plugin.toml does not declare in events")
        if self._emit is None or not session_id:
            return False
        result = call(self._emit, session_id, self.id, event, dict(payload), name=f"{self.id}:emit")
        return result is True

    def complete(self, task: str, system: str, user: str, *, json: bool = False, max_tokens: int | None = None,
                 timeout: float | None = None, temperature: float | None = None,
                 images: Sequence[tuple[str, bytes]] = ()) -> Completion:
        declared = next((t for t in self._manifest.tasks if t.name == task), None)
        if declared is None:
            raise PluginError(f"plugin {self.id} asked for the side task {task!r}, which its plugin.toml does not "
                              "declare")
        if self._complete is None:
            raise NoModel(f"no model is available to plugin {self.id} in this process")
        return self._complete(task, system, user, json=json, max_tokens=max_tokens, timeout=timeout,
                              temperature=temperature, images=tuple(images), inherit=declared.inherit)

    def check_url(self, url: str, *, private_ok: bool = True) -> UrlVerdict:
        from hermes.core.config.store import Config
        from hermes.tools.browser.urls import judge

        user = self._user_config()
        normalized, refused = judge(url, Config(user, user), self._environ, self._home.path, local=private_ok)
        if refused is None:
            return UrlVerdict(normalized)
        block = refused.block or {}
        return UrlVerdict(normalized, UrlRefusal(refused.error, block.get("host", ""), block.get("rule", ""),
                                                 block.get("source", "")))

    def redact(self, text: str) -> str:
        from hermes.core.redact import Mode, Redactor

        return str(Redactor().redact(text, Mode(force=True))) if text else text

    def redact_value(self, value: JsonValue) -> JsonValue:
        from hermes.cli.commands.config.keys import redact_value  # the config command's module: on first use

        return redact_value(value)

    def program(self, name: str) -> Path | None:
        if name == "chromium":
            return self._chromium()
        try:
            import pm

            tool = pm.find_tool(pm.Layout.resolve({**self._environ, "HERMES_HOME": str(self._home.path)}), name)
            if tool is not None and tool.binary:
                return Path(tool.binary)
        except Exception:
            log.debug("pm has no %s for plugin %s", name, self.id, exc_info=True)
        found = shutil.which(name)
        return Path(found) if found else None

    def python_child(self) -> ChildPython:
        """Hermes' interpreter with the environment every child of Hermes gets (`child_environ`: credentials
        only by name), the profile's HERMES_HOME, and the plugin's side environment on PYTHONPATH (`main` ran its
        plugins' helpers with its own interpreter and PYTHONPATH the same way)."""
        from hermes.plugins import requirements
        from hermes.tools.exec.child_env import child_environ

        environ = child_environ(self._environ)
        environ["HERMES_HOME"] = str(self._home.path)
        paths = [*requirements.import_path(self._manifest, self._home, self._environ),
                 *(p for p in environ.get("PYTHONPATH", "").split(os.pathsep) if p)]
        if paths:
            environ["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(paths))
        return ChildPython((sys.executable, "-P"), environ)

    def _chromium(self) -> Path | None:
        """The Chromium Hermes' own browser launches for this profile: `browser.executable_path`, pm's, the Docker
        image's baked one, Termux's (`main`'s `chromium_executable()`, which its plugins called)."""
        from hermes.tools import runtime

        browser = self._user_config().get("browser")
        pinned = browser.get("executable_path") if isinstance(browser, Mapping) else None
        environ = {**self._environ, "HERMES_HOME": str(self._home.path)}
        try:
            found = runtime.chromium(self._home.path, environ, expand_user(str(pinned or "").strip(), environ))
        except runtime.Missing as missing:
            raise PluginError(str(missing)) from None
        return Path(found) if found else None

    @cached_property
    def models(self) -> ModelFacts:
        from hermes.core.config.store import ConfigStore
        from hermes.plugins.runtime.facts import HostModelFacts

        return HostModelFacts(self._home, ConfigStore(self._home.path).load(lookup=self._lookup).data, self._environ)

    def profiles(self) -> Profiles:
        from hermes.plugins.runtime.facts import profiles

        return profiles(self._home)

    @property
    def state(self) -> object:
        return self._state

    def adopt(self, state: object) -> None:
        """Keep what the plugin's `setup` returned (the activation calls this once, after setup)."""
        self._state = state

    @property
    def backends(self) -> Backends:
        if self._backends is None:
            raise PluginError(f"plugin {self.id}: backend selection is not available in this process")
        return self._backends

    def on_close(self, callback: Callable[[], None]) -> None:
        self._closers.append(callback)

    def close(self) -> None:
        """Run every `on_close` callback, newest first; one that fails is logged and the rest still run."""
        while self._closers:
            closer = self._closers.pop()
            result = call(closer, deadline=10.0, name=f"{self.id}:close")
            if isinstance(result, Failed):
                self.log.warning("plugin %s: a close callback failed", self.id)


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


class Settings(Mapping[str, object]):
    """A plugin's settings as read now: a `strict` setting whose stored value does not fit raises its
    `SettingError` when it is read; the others read normally."""

    def __init__(self, values: Mapping[str, object], refused: Mapping[str, SettingError]) -> None:
        self._values, self._refused = dict(values), dict(refused)

    def __getitem__(self, key: str) -> object:
        if key in self._refused:
            raise self._refused[key]
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter((*self._values, *self._refused))

    def __len__(self) -> int:
        return len(self._values) + len(self._refused)

    def problem(self, key: str) -> SettingError | None:
        """Why a strict setting's stored value is refused (what `hermes plugins config` shows), else None."""
        return self._refused.get(key)


_KINDS = {"string": "text", "boolean": "true or false", "integer": "a whole number", "number": "a number",
          "list": "a list"}


def resolve_setting(setting: Setting, own: tuple[str, object], fallback: tuple[str, object],
                    from_env: str | None) -> object:
    """(API 1.6) The value of a non-secret setting, or the `SettingError` a strict one is refused with. Order:
    `env_first`'s variable, the plugin's own entry, the `config` fallback location, the variable, the default.
    A strict setting refuses a stored value that does not fit; the others pass over it."""
    places: list[tuple[str, object]] = []
    if setting.env_first and from_env is not None:
        places.append((setting.env, _parse(setting.type, from_env)))
    places += [own, fallback]
    for where, value in places:
        if value is None or not where:
            continue
        if setting.accepts(value):
            return value
        if setting.strict:
            if setting.choices and _fits_type(setting, value):
                accepted = ", ".join(str(choice) for choice in setting.choices)
                return SettingError(f"{where} is {value!r}; use one of {accepted}", setting.key, value)
            return SettingError(f"{where} must be {_KINDS[setting.type]} (got {value!r})", setting.key, value)
    return setting_value(setting, None, None if setting.env_first else from_env)


def _fits_type(setting: Setting, value: object) -> bool:
    return Setting(setting.key, setting.type).accepts(value)


def setting_value(setting: Setting, stored: Any, from_env: str | None = None) -> Any:
    """The setting's value: what the user stored when it has the declared type, else its variable, else its
    default. A value of the wrong type is ignored rather than handed to the plugin."""
    if stored is not None and setting.accepts(stored):
        return stored
    if from_env is not None:
        parsed = _parse(setting.type, from_env)
        if parsed is not None and setting.accepts(parsed):
            return parsed
    return setting.default


def _parse(kind: str, raw: str) -> Any:
    if kind == "string":
        return raw
    if kind == "boolean":  # a word that is neither (`maybe`) is no value: the next place is read (main's `_flag`)
        word = raw.strip().lower()
        return True if word in TRUE_WORDS else False if word in FALSE_WORDS else None
    if kind in ("integer", "number"):
        try:
            return int(raw.strip()) if kind == "integer" else float(raw.strip())
        except ValueError:
            return None
    return [part.strip() for part in raw.split(",") if part.strip()]
