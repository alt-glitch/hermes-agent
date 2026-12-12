"""The profile's config files as the settings verbs see them, on `hermes.core.config`.

A read takes `config.yaml` once and answers its tree and its revision from the same bytes, so a
client never pairs values with a revision they did not come from. A write is one
`ConfigStore.update` (read-modify-write under the file's lock); the revision check runs inside it.
"""

import datetime as dt
import hashlib
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.core.config import layers, schema
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.fs import LockTimeout
from hermes.core.profiles.ownership import marker
from hermes.rpc import events as ev
from hermes.rpc.server import Fail
from hermes.rpc.transport.codec import Json

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services

# Leaf names that hold a credential wherever they appear, beyond what the schema declares.
_HEADER_BLOCKS = frozenset({"headers", "default_headers", "extra_headers"})
_SECRET_SUFFIXES = ("_key", "_token", "_secret", "password")


@dataclass(frozen=True, slots=True)
class Snapshot:
    user: Mapping[str, object]
    """The file's own tree."""
    revision: str

    @property
    def merged(self) -> dict[str, object]:
        """Defaults with the file on top, `${VAR}` references left as written."""
        return layers.user_layer(self.user)


class Stale(Exception):
    def __init__(self, current: str) -> None:
        super().__init__(current)
        self.current = current


def store(home: Home) -> ConfigStore:
    return ConfigStore(home.path)


def revision_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def read(home: Home) -> Snapshot:
    try:
        doc = store(home).document()
    except Unreadable as error:
        raise Fail("internal", f"config.yaml cannot be read: {error}") from None
    return Snapshot(doc.data, revision_of(doc.text))


def write(home: Home, change: Callable[[Document], object], revision: str | None = None) -> Snapshot:
    """Apply *change* in one locked write; refuse with `conflict` when the file is not at *revision*."""

    def guarded(doc: Document) -> None:
        if revision is not None and revision_of(doc.text) != revision:
            raise Stale(revision_of(doc.text))
        change(doc)

    try:
        doc = store(home).update(guarded)
    except Stale as stale:
        raise Fail("conflict", "config.yaml changed since that revision; read it again",
                   revision=stale.current) from None
    except LockTimeout:
        raise Fail("busy", "another program is writing config.yaml; retry") from None
    except Unreadable as error:
        raise Fail("internal", f"config.yaml cannot be read: {error}") from None
    return Snapshot(doc.data, revision_of(doc.text))


def changed(services: Services, *keys: str) -> None:
    services.streams.emit(None, ev.ConfigChanged(keys=tuple(keys)))


def environ(home: Home | None = None) -> dict[str, str]:
    """Process settings for the host, overlaid with the profile's `.env` only for profile actions."""
    base = dict(os.environ)
    if home is None or marker(home):
        return base
    return {**base, **store(home).env().resolve(base)}


def is_secret(path: tuple[str, ...]) -> bool:
    """The schema decides for the keys it knows; under user-named blocks (MCP server env, custom
    headers) a credential-shaped leaf name is treated as a secret too."""
    # Header names are arbitrary, including provider-specific credential headers.
    # A dotted-key lookup must redact these just like a whole-tree read.
    if _HEADER_BLOCKS.intersection(path):
        return True
    known = schema.field(path)
    if known is not None:
        return known.secret
    leaf = path[-1].lower().replace("-", "_") if path else ""
    if leaf in ("apikey", "key_cmd", "authorization", "cookie"):
        return True
    return schema.is_secret(path) or leaf in schema.SECRET_LEAVES or leaf.endswith(_SECRET_SUFFIXES)


def public(value: object, path: tuple[str, ...]) -> Json:
    """*value* as JSON with every secret leaf below *path* left out."""
    if isinstance(value, Mapping):
        return {str(k): public(v, (*path, str(k))) for k, v in value.items() if not is_secret((*path, str(k)))}
    if isinstance(value, (list, tuple)):
        return [public(v, (*path, str(i))) for i, v in enumerate(value)]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return str(value)
