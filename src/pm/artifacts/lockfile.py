"""`pm/lock.json`: every tool artifact pinned by URL and sha256, per target.

The file format is `main`'s (Nix reads it as data): `{"schema": 1, "packages": {name:
{"version", "artifacts": {target or "any": {url, sha256} or [...]}}}}`. It is parsed once into
frozen values; a malformed sha256 or URL is refused at the boundary, before it can become a store
path (PM-07). Saving merges only the rows this process changed, under the file's lock, and refuses
a row another writer changed meanwhile.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from pm.disk.fs import atomic_write, decode_json, locked
from pm.artifacts.target import Target

SCHEMA: Final = 1
ANY: Final = "any"
_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_URL: Final = re.compile(r"(https?|file)://[^\s\\]+|docker://[^\s\\]+")


class LockError(ValueError):
    """The lock file is malformed, or a row changed under a writer."""


@dataclass(frozen=True, slots=True)
class Artifact:
    url: str
    sha256: str | None  # None only for a docker:// image reference, pinned by its digest

    @classmethod
    def parse(cls, value: Any, where: str) -> Artifact:
        if not isinstance(value, dict) or not isinstance(value.get("url"), str):
            raise LockError(f"{where}: an artifact is an object with a url")
        url, sha = value["url"], value.get("sha256")
        if not _URL.fullmatch(url) or "/../" in url:
            raise LockError(f"{where}: malformed url {url!r}")
        if sha is None:
            if not url.startswith("docker://"):
                raise LockError(f"{where}: {url} has no sha256")
        elif not isinstance(sha, str) or not _SHA256.fullmatch(sha):
            raise LockError(f"{where}: sha256 must be 64 lowercase hex digits, not {sha!r}")
        return cls(url, sha)

    def to_json(self) -> dict[str, str]:
        return {"url": self.url} if self.sha256 is None else {"sha256": self.sha256, "url": self.url}

    @property
    def filename(self) -> str:
        return self.url.rsplit("/", 1)[-1].split("?", 1)[0]


@dataclass(frozen=True, slots=True)
class Pin:
    name: str
    version: str
    artifacts: Mapping[str, tuple[Artifact, ...]]  # key: a Target value or ANY

    def for_target(self, target: Target) -> tuple[Artifact, ...] | None:
        """The artifacts *target* installs, in unpack order, or None when the pin skips it."""
        found = self.artifacts.get(target.value)
        return found if found is not None else self.artifacts.get(ANY)

    @property
    def targets(self) -> frozenset[Target]:
        if ANY in self.artifacts:
            return frozenset(Target)
        return frozenset(Target(key) for key in self.artifacts)

    def identity(self, target: Target) -> tuple[str, ...]:
        """What makes an installed entry this pin's: the artifact digests (or urls)."""
        return tuple(a.sha256 or a.url for a in self.for_target(target) or ())

    @classmethod
    def parse(cls, name: str, value: Any) -> Pin:
        if not isinstance(value, dict) or not isinstance(value.get("version"), str) or not value["version"]:
            raise LockError(f"{name}: a pin has a version string")
        raw = value.get("artifacts")
        if not isinstance(raw, dict) or not raw:
            raise LockError(f"{name}: a pin has artifacts")
        artifacts: dict[str, tuple[Artifact, ...]] = {}
        for key, rows in raw.items():
            if key != ANY:
                try:
                    Target.parse(key)
                except ValueError as error:
                    raise LockError(f"{name}: {error}") from None
            listed = rows if isinstance(rows, list) else [rows]
            if not listed:
                raise LockError(f"{name}/{key}: no artifacts")
            artifacts[key] = tuple(Artifact.parse(row, f"{name}/{key}") for row in listed)
        return cls(name, value["version"], artifacts)

    def to_json(self) -> dict[str, Any]:
        rows: dict[str, Any] = {}
        for key, artifacts in sorted(self.artifacts.items()):
            encoded = [a.to_json() for a in artifacts]
            rows[key] = encoded[0] if len(encoded) == 1 else encoded
        return {"artifacts": rows, "version": self.version}


@dataclass(frozen=True, slots=True)
class Lock:
    pins: Mapping[str, Pin]
    path: Path | None = field(default=None, compare=False)

    def __getitem__(self, name: str) -> Pin:
        return self.pins[name]

    def get(self, name: str) -> Pin | None:
        return self.pins.get(name)

    @property
    def names(self) -> list[str]:
        return sorted(self.pins)

    @classmethod
    def parse(cls, value: Any, path: Path | None = None) -> Lock:
        if not isinstance(value, dict) or value.get("schema") != SCHEMA or not isinstance(value.get("packages"), dict):
            raise LockError(f"{path or 'lock'}: not a schema {SCHEMA} pm lock")
        return cls({name: Pin.parse(name, row) for name, row in value["packages"].items()}, path)

    @classmethod
    def load(cls, path: Path) -> Lock:
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise LockError(f"cannot read {path}: {error}") from None
        try:
            value = decode_json(raw)
        except ValueError as error:
            raise LockError(f"{path}: {error}") from None
        return cls.parse(value, path)

    def to_bytes(self) -> bytes:
        body = {"packages": {name: pin.to_json() for name, pin in sorted(self.pins.items())}, "schema": SCHEMA}
        return (json.dumps(body, indent=2, sort_keys=True) + "\n").encode("ascii")

    def with_pin(self, pin: Pin) -> Lock:
        return Lock({**self.pins, pin.name: pin}, self.path)


def save_pins(path: Path, base: Lock, changed: list[Pin]) -> Lock:
    """Write *changed* rows into the lock at *path*. Refuses (LockError) when another writer
    changed one of those rows since *base* was read; rows nobody here changed are kept as they
    are on disk now."""
    with locked(path.with_name(f".{path.name}.lock")):
        current = Lock.load(path) if path.exists() else Lock({}, path)
        merged = dict(current.pins)
        for pin in changed:
            if current.get(pin.name) != base.get(pin.name) and current.get(pin.name) != pin:
                raise LockError(f"{pin.name} changed in {path}; read the lockfile again and retry")
            merged[pin.name] = pin
        updated = Lock(merged, path)
        if updated.to_bytes() != (path.read_bytes() if path.exists() else b""):
            atomic_write(path, updated.to_bytes())
        return updated
