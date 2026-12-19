"""The one writer of setup: typed changes into `config.yaml`, `.env` and `auth.json`, through their stores.

`config.yaml` through `ConfigStore.update` (locked, spliced so comments and order stay, owner-only when new,
an unreadable file refused rather than replaced), `.env` through `update_env`, `auth.json` through
`AuthStore.transact`. A config file setup creates gets what `main` gives a new file: `_config_version` at the
first write and, at the end of the run, the commented tail of `config_tail.txt` (`main`'s text, as data).
"""

import functools
import shutil
from collections.abc import Callable, Mapping, Sequence
from importlib import resources
from pathlib import Path
from typing import Any, assert_never

from hermes.core.config import schema
from hermes.core.config.env import EnvFile
from hermes.core.config.migrations import CONFIG_VERSION
from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import Document
from hermes.core.fs import write_secret
from hermes.services.setup.changes import (
    Change,
    ClearEnv,
    DropValue,
    Reset,
    SaveEndpoint,
    SecretInConfig,
    SetEnv,
    SetKey,
    SetRoute,
    SetSecretRef,
    SetTree,
    SetValue,
    Stamp,
    Value,
)

_ENDPOINT_FIELDS = ("api_key", "api", "key_env", "api_key_env")


def config_comments() -> str:
    """Example sections appended to a newly saved config."""
    return resources.files("hermes.services.setup").joinpath("config_tail.txt").read_text(encoding="utf-8")


def seed_config(path: Path, template: Path) -> bool:
    """Create a missing config.yaml as the installers do (`main`'s `seed_config_file`, shared by `hermes config
    edit` and `hermes doctor --fix`): a copy of *template* (`cli-config.yaml.example`, its display keys commented
    out), else the version stamp and the commented tail; owner-only either way. Never the defaults written out:
    the gateway merges no defaults, so every written display key would beat each platform's own (`main` #121230).
    True when the template was copied."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if template.is_file():
        shutil.copy2(template, path)
        path.chmod(0o600)
        return True
    write_secret(path, f"_config_version: {CONFIG_VERSION}\n" + config_comments())
    return False


class Files:
    """One home's setup files. `created` is true once this run created `config.yaml`."""

    def __init__(self, home: Path, *, select_route: Callable[[SetRoute], None] | None = None) -> None:
        self.home = home
        # A fallback picker takes the selected route without replacing the primary, even temporarily.
        self.select_route = select_route
        self.store = ConfigStore(home)
        self.created = False

    def apply(self, *changes: Change, whole: bool = True) -> None:
        """Write *changes* in order: the `config.yaml` ones of one call in one locked update (one save, as
        `main` saves once after setting several keys), each `.env` one as it comes. `whole=False`: `main`'s
        one-key writer (the shared-metrics answer): no `_config_version` stamp and no commented tail on create
        (`main`'s whole-config save adds both)."""
        edits: list[Callable[[Document], None]] = []
        stamp = routed = False
        for change in changes:
            match change:
                case SetRoute() if self.select_route is not None:
                    self.select_route(change)
                    stamp = True
                case SetRoute():
                    edits.append(self._route(change))
                    stamp = routed = True
                case SetEnv(name=name, value=value):
                    self.store.update_env(lambda env, n=name, v=value: env.set(n, v))
                case SetKey(name=name, value=secret, reference=reference):
                    self.store.update_env(lambda env, n=name, v=secret: env.set(n, v.reveal()))
                    if reference is not None:
                        edits.append(_setter(reference, "${" + name + "}", True))
                        stamp = True
                case ClearEnv(name=name):
                    self.store.update_env(lambda env, n=name: env.delete(n))
                case SetValue(path=path, value=value, always=always):
                    if schema.is_secret(path):
                        raise SecretInConfig(".".join(path))
                    edits.append(_setter(path, value, always))
                    stamp = True
                case SetSecretRef(path=path, name=name):
                    edits.append(_setter(path, f"${{{name}}}" if name else "", False))
                    stamp = True
                case SetTree(path=path, value=tree):
                    if schema.is_secret(path):
                        raise SecretInConfig(".".join(path))
                    edits.append(functools.partial(_set_tree, path=path, value=tree))
                    stamp = True
                case DropValue(path=path, prune_empty=prune):
                    edits.append(functools.partial(_drop, path=path, prune_empty=prune))
                case Stamp():
                    stamp = True
                case Reset():
                    edits.append(_reset)
                    stamp = True
                case _:
                    assert_never(change)
        if edits or stamp:
            self._config(edits, stamp=stamp, whole=whole)
        if routed:
            self._deactivate()

    def apply_env(self, changes: Sequence[SetKey | SetEnv], before: Mapping[str, str | None]) -> bool:
        """Commit the fields of one platform together, unless the profile changed in the meantime."""
        def update(env: EnvFile) -> bool:
            if any(env.get(name) != previous for name, previous in before.items()):
                return False
            for change in changes:
                value = change.value.reveal() if isinstance(change, SetKey) else change.value
                env.set(change.name, value)
            return True

        return self.store.update_env(update)

    def _config(self, edits: list[Callable[[Document], None]], *, stamp: bool, whole: bool) -> None:
        """One locked update. A file this creates gets `_config_version` after the batch's keys (`main`
        writes a new file in its defaults' order, the version last)."""
        fresh = not self.store.config_path.exists()
        if fresh and not stamp:
            return  # nothing to remove from a file that is not there

        def edit(doc: Document) -> None:
            for one in edits:
                one(doc)
            if stamp and whole and "_config_version" not in doc.data:  # main stamps every file it saves
                doc.set(("_config_version",), CONFIG_VERSION)

        self.store.update(edit)
        self.created = self.created or (whole and fresh and self.store.config_path.exists())

    def _route(self, route: SetRoute) -> Callable[[Document], None]:
        """`main`'s order: default, provider, base_url, api_mode (dropped when the runtime should detect it)."""
        before = self.store.user().get("model")
        before = before if isinstance(before, dict) else {}
        return functools.partial(_write_route, route, before)

    def _deactivate(self) -> None:
        """A route that names a provider by key: `auth.json` no longer points at a login (`main`'s
        `active_provider: null`)."""
        from hermes.model import AuthStore

        def deactivate(document: dict[str, Any]) -> None:
            document.setdefault("version", 1)  # first, as main orders a new file
            document.setdefault("providers", {})
            document["active_provider"] = None

        AuthStore.at(self.home).transact(deactivate)

    # -- reads -------------------------------------------------------------------------------------

    def apply_endpoint(self, row: SaveEndpoint) -> bool:
        """Save a `custom_providers` row (see `SaveEndpoint`); True when it is a new row."""
        added = [False]

        def edit(doc: Document) -> None:
            listed = doc.get(("custom_providers",))
            rows = [dict(r) for r in listed] if isinstance(listed, list) else []
            match = next((r for r in rows if isinstance(r, dict)
                          and str(r.get("base_url", "")).rstrip("/") == row.base_url.rstrip("/")), None)
            if match is None:
                fresh: dict[str, object] = {"name": row.name, "base_url": row.base_url}
                fresh.update({k: v for k, v in (("key_env", row.key_env), ("model", row.model),
                                                ("api_mode", row.api_mode)) if v})
                if row.model and row.context_length:
                    fresh["models"] = {row.model: {"context_length": row.context_length}}
                rows.append(fresh)
                added[0] = True
            else:
                if row.model:
                    match["model"] = row.model
                if row.model and row.context_length:
                    models = match.get("models")
                    match["models"] = {**(models if isinstance(models, dict) else {}),
                                       row.model: {"context_length": row.context_length}}
                if row.api_mode:
                    match["api_mode"] = row.api_mode
                else:
                    match.pop("api_mode", None)
                if row.key_env:
                    match["key_env"] = row.key_env
                    match.pop("api_key", None)
            doc.set(("custom_providers",), rows)

        self.store.update(edit)
        return added[0]

    def finish(self) -> None:
        """Last write of a run that created config.yaml: `main`'s commented tail after every key."""
        if self.created:
            tail = config_comments()
            self.store.update(lambda doc: doc.append_comments(tail))
            self.created = False


_MISSING = object()


def _leaves(tree: object, base: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    if isinstance(tree, dict) and tree:
        out: list[tuple[str, ...]] = []
        for key, value in tree.items():
            out.extend(_leaves(value, (*base, str(key))))
        return out
    return [base] if base else []


def _at(tree: object, path: tuple[str, ...]) -> object:
    node = tree
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return _MISSING
        node = node[key]
    return node


def _write_route(route: SetRoute, before: Mapping[str, object], doc: Document) -> None:
    reference = f"${{{route.key_env}}}" if route.key_env else None
    if not isinstance(doc.get(("model",)), dict):  # a new section is written whole, in block style
        section: dict[str, object] = {"default": route.model, "provider": route.provider}
        if route.base_url is not None:
            section["base_url"] = route.base_url
        if reference is not None:
            section["api_key"] = reference
        if route.api_mode:
            section["api_mode"] = route.api_mode
        doc.set(("model",), section)
    doc.set(("model", "default"), route.model)
    doc.set(("model", "provider"), route.provider)
    if route.base_url is not None:
        doc.set(("model", "base_url"), route.base_url)
    if route.api_mode:
        doc.set(("model", "api_mode"), route.api_mode)
    else:
        doc.delete(("model", "api_mode"))
    for stale in _ENDPOINT_FIELDS:  # the previous route's credential pointers (ROUTE-SWITCH-STALE)
        if not (stale == "api_key" and reference is not None):
            doc.delete(("model", stale))
    if reference is not None:
        doc.set(("model", "api_key"), reference)
    if (before.get("provider"), before.get("default")) != (route.provider, route.model):
        doc.delete(("model", "context_length"))  # a pin for the model it was set for


def _setter(path: tuple[str, ...], value: Value, always: bool) -> Callable[[Document], None]:
    stored = list(value) if isinstance(value, tuple) else value

    def edit(doc: Document) -> None:
        if not always and _at(doc.data, path) is _MISSING and _at(schema.defaults(), path) == stored:
            return  # main's save strips a value equal to its default that the file did not have
        doc.set(path, stored)

    return edit


def _set_tree(doc: Document, *, path: tuple[str, ...], value: Any) -> None:
    doc.set(path, value)


def _drop(doc: Document, path: tuple[str, ...], *, prune_empty: bool = False) -> None:
    if doc.delete(path) and prune_empty:
        # Decide inside the same locked update, so a concurrently added sibling survives.
        while (path := path[:-1]) and doc.get(path) == {}:
            doc.delete(path)


def _reset(doc: Document) -> None:
    """Every value that differs from its default goes; comments and values already at their default
    stay (as `main`'s save of its defaults over the user's file leaves them)."""
    defaults = schema.defaults()
    for path in list(_leaves(doc.data)):
        if path != ("_config_version",) and _at(defaults, path) != _at(doc.data, path):
            doc.delete(path)
    for top in [k for k, v in doc.data.items() if isinstance(v, dict) and not v]:
        doc.delete((top,))
