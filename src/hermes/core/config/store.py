"""One profile's ``config.yaml`` and ``.env`` on disk.

Every write is a read-modify-write under the file's kernel lock (``config.yaml.lock``,
``.env.lock``): the current bytes are read inside the lock, the change is applied to them, and
the result is published atomically, so two writers never drop each other's change
(CFG-LOST-UPDATE). A file that exists but cannot be read or parsed raises ``Unreadable`` and is
never replaced (CFG-BLANK-READ-CLOBBER). A change that leaves the text as it was writes nothing
(CFG-NOOP-SAVE). A literal secret written into ``config.yaml`` is moved to ``.env`` and the
YAML keeps a ``${NAME}`` reference (SECRET-ROUTING).
"""

import os
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from hermes.core.config import backups, layers, schema
from hermes.core.config.env import EnvFile
from hermes.core.config.section import Section
from hermes.core.config.yaml import Document, YamlError, same
from hermes.core.fs import FileLock, atomic_write, write_secret

SecretNamer = Callable[[tuple[str, ...], Mapping[str, Any]], str]
T = TypeVar("T")


def managed_directory(environ: Mapping[str, str]) -> Path | None:
    override = environ.get("HERMES_MANAGED_DIR", "").strip()
    return Path(override) if override else (None if os.name == "nt" else Path("/etc/hermes"))


class Unreadable(Exception):
    """A config file exists but cannot be read or parsed. It is never overwritten."""

    def __init__(self, path: Path, error: BaseException) -> None:
        super().__init__(path, error)  # args rebuild it: a fallback config holding it is copied
        self.path, self.error = path, error

    def __str__(self) -> str:
        return f"{self.path}: {self.error}"


@dataclass(frozen=True, slots=True)
class Config:
    """One profile's effective configuration at one moment. Read-only by contract: callers
    that need to change it take ``to_dict()``."""

    data: Mapping[str, Any]
    user: Mapping[str, Any] = field(default_factory=dict)  # the file's own tree, unmerged
    _views: dict[type[Section], Section] = field(default_factory=dict, compare=False, repr=False)

    def view[S: Section](self, section: type[S]) -> S:
        """The typed, read-only view of one section (`hermes.core.config.views`), parsed once per
        Config. Values of the wrong kind are on its `problems`; their defaults were used."""
        found = self._views.get(section)
        if isinstance(found, section):
            return found
        parsed = section.of(self.data)
        self._views[section] = parsed
        return parsed

    def get(self, key: str | tuple[str, ...], default: Any = None) -> Any:
        """The value at a dotted key or a path tuple (for keys that hold dots)."""
        path = tuple(key.split(".")) if isinstance(key, str) else key
        return layers.get(self.data, *path, default=default)

    def to_dict(self) -> dict[str, Any]:
        return _copy(self.data)


def copy_tree(value: Any) -> Any:
    """A caller-owned copy of a shared tree."""
    return _copy(value)


def _copy(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy(v) for v in value]
    return value


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise Unreadable(path, error) from error


def _decode(path: Path, raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Unreadable(path, error) from error


_PARSED: dict[Path, tuple[bytes, dict[str, object]]] = {}


def read_tree(path: Path) -> dict[str, Any]:
    """A config file's tree, parsed once per distinct content (shared: never mutate it).
    ``FileNotFoundError`` when it does not exist; ``Unreadable`` when it cannot be read or parsed."""
    return _read_tree(path)[1]


def _read_tree(path: Path) -> tuple[bytes, dict[str, Any]]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise
    except OSError as error:
        raise Unreadable(path, error) from error
    key = path.absolute()
    with _CACHE_GUARD:
        hit = _PARSED.get(key)
    if hit is not None and hit[0] == raw:
        return hit
    try:
        data = Document(_decode(path, raw)).data
    except YamlError as error:
        raise Unreadable(path, error) from error
    with _CACHE_GUARD:
        _PARSED[key] = (raw, data)
    return raw, data


type _Signature = tuple[bytes, str, dict[str, str | None], dict[str, str | None]]
_EFFECTIVE: dict[Path, tuple[_Signature, Config]] = {}
_CACHE_GUARD = threading.Lock()


def _secret_leaves(tree: Any, base: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], str]]:
    if isinstance(tree, dict):
        for k, v in tree.items():
            yield from _secret_leaves(v, (*base, str(k)))
    elif isinstance(tree, list):
        for i, v in enumerate(tree):
            yield from _secret_leaves(v, (*base, str(i)))
    elif isinstance(tree, str) and tree.strip() and not layers.is_reference(tree) and schema.is_secret(base):
        yield base, tree


@dataclass(frozen=True, slots=True)
class ConfigStore:
    """The config files of the profile home at ``root``."""

    root: Path
    secret_name: SecretNamer = lambda path, _data: schema.secret_env_name(path)
    # Told each (name, value) a write moved to .env, so the caller's process sees it at once.
    on_secret: Callable[[str, str], None] | None = None
    fold_case: bool = os.name == "nt"
    config_name: str = "config.yaml"

    @classmethod
    def file(cls, path: Path, *, on_secret: Callable[[str, str], None] | None = None) -> ConfigStore:
        """The store for one explicit config file (its ``.env`` is the one beside it)."""
        return cls(Path(path).parent, config_name=Path(path).name, on_secret=on_secret)

    @property
    def config_path(self) -> Path:
        return self.root / self.config_name

    @property
    def env_path(self) -> Path:
        return self.root / ".env"

    # --- config.yaml ---------------------------------------------------------------------

    def document(self) -> Document:
        """The file as it is now (an empty document when it does not exist)."""
        raw = _read(self.config_path)
        if raw is None:
            return Document("")
        try:
            return Document(_decode(self.config_path, raw))
        except YamlError as error:
            raise Unreadable(self.config_path, error) from error

    def user(self, *, keep_good: bool = False) -> dict[str, Any]:
        """The shared, parsed user tree. Only active settings should update the recovery copy."""
        return self._user(keep_good=keep_good)[1]

    def _user(self, *, keep_good: bool) -> tuple[bytes, dict[str, Any]]:
        try:
            raw, tree = _read_tree(self.config_path)
        except FileNotFoundError:
            return b"", {}
        if keep_good and self.config_name == "config.yaml":
            # Keep the bytes we parsed, even if an editor has already replaced the file.
            backups.keep_copy(self.config_path, "good", raw)
        return raw, tree

    def load(self, *, lookup: layers.Lookup, managed: Mapping[str, Any] | None = None,
             managed_lookup: layers.Lookup | None = None, keep_good: bool = False) -> Config:
        """The effective config, rebuilt only when the file, the managed tree or a value one
        of their ``${VAR}`` references read has changed."""
        raw, user = self._user(keep_good=keep_good)
        managed = managed or {}
        # The cache key and the values it describes must come from the same read.
        names, pinned = set(layers.refs(user)), set(layers.refs(managed))
        if managed_lookup is None:
            names.update(pinned)
        values = {name: lookup(name) for name in sorted(names)}
        policy = values if managed_lookup is None else {name: managed_lookup(name) for name in sorted(pinned)}
        signature = (raw, repr(managed), values, policy)
        key = self.config_path.absolute()
        with _CACHE_GUARD:
            hit = _EFFECTIVE.get(key)
        if hit is not None and hit[0] == signature:
            return hit[1]
        config = Config(layers.effective(user, lookup=values.get, managed=managed, managed_lookup=policy.get), user)
        with _CACHE_GUARD:
            _EFFECTIVE[key] = (signature, config)
        return config

    def update(self, change: Callable[[Document], object]) -> Document:
        """Apply ``change`` to the current file under its lock and publish the result. A new
        file is owner-only; an existing one keeps its mode (a shared-group home stays shared)."""
        self.root.mkdir(parents=True, exist_ok=True)
        with FileLock.beside(self.config_path):
            exists = self.config_path.exists()
            doc = self.document()
            before_text, before = doc.text, _copy(doc.data)
            change(doc)
            self._route_secrets(doc, before)
            if doc.text != before_text:
                (atomic_write if exists else write_secret)(self.config_path, doc.text)
            return doc

    def set(self, path: tuple[str, ...], value: Any) -> Document:
        return self.update(lambda doc: doc.set(path, value))

    def delete(self, path: tuple[str, ...]) -> Document:
        return self.update(lambda doc: doc.delete(path))

    def save(self, read: Mapping[str, object], edited: Mapping[str, object]) -> Document:
        """Write a whole tree the caller edited from what it ``read`` earlier, outside the lock:
        only the caller's own changes land on the file as it is now, so a writer that saved in
        between keeps its edits (CFG-LOST-UPDATE for whole-tree writers)."""
        return self.update(lambda doc: doc.replace(layers.rebase(read, edited, doc.data)))

    def _route_secrets(self, doc: Document, before: Mapping[str, Any]) -> None:
        known = {value for _path, value in _secret_leaves(before)}  # already in the file: not a new write
        moved = [(path, value) for path, value in _secret_leaves(doc.data)
                 if value not in known and not same(_at(before, path), value)]
        if not moved:
            return
        names = [(path, value, self.secret_name(path, doc.data)) for path, value in moved]

        def write(env: EnvFile) -> None:
            for _path, value, name in names:
                env.set(name, value)

        self.update_env(write)
        if self.on_secret is not None:
            for _path, value, name in names:
                self.on_secret(name, value)
        for path, _value, name in names:
            doc.set(path, f"${{{name}}}")

    # --- .env ---------------------------------------------------------------------------

    def env(self) -> EnvFile:
        raw = _read(self.env_path)
        return EnvFile.parse(raw or b"", fold_case=self.fold_case)

    def update_env(self, change: Callable[[EnvFile], T]) -> T:
        """Apply ``change`` to ``.env`` under ``.env.lock``; a new file is owner-only, an existing
        one keeps its mode (a 0640 Docker mount stays readable)."""
        self.root.mkdir(parents=True, exist_ok=True)
        with FileLock.beside(self.env_path):
            raw = _read(self.env_path)
            env = EnvFile.parse(raw or b"", fold_case=self.fold_case)
            before = env.text
            result = change(env)
            if env.text != before:
                if raw is None:
                    write_secret(self.env_path, env.render())
                else:
                    atomic_write(self.env_path, env.render())
            return result

    def set_secret(self, name: str, value: str) -> None:
        self.update_env(lambda env: env.set(name, value))

    def delete_secret(self, name: str) -> bool:
        return self.update_env(lambda env: env.delete(name))


def _at(tree: Any, path: tuple[str, ...]) -> Any:
    node = tree
    for key in path:
        if isinstance(node, dict) and key in node:
            node = node[key]
        elif isinstance(node, list) and key.isdigit() and int(key) < len(node):
            node = node[int(key)]
        else:
            return None
    return node
