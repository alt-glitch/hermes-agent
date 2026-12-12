"""Profile-local history retention. An absent key permits a reminder. A saved false does not."""

import contextlib
import time
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from hermes.core import fs
from hermes.core.config.store import ConfigStore, managed_directory
from hermes.core.config.views import SessionsSection
from hermes.core.config.yaml import Document
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.scalars import parse_float, parse_int

_KEY = ("sessions", "auto_prune")
_SNOOZE = ".auto_prune_prompt.json"
SAVE_FAILED = "Could not save sessions.auto_prune; check disk space and config.yaml permissions."


class Origin(StrEnum):
    DEFAULT = "default"
    USER = "your setting"
    MANAGED = "set by your administrator"


@dataclass(frozen=True, slots=True)
class Choice:
    origin: Origin
    settings: SessionsSection
    valid: bool
    archive_days: float | None

    @property
    def enabled(self) -> bool:
        return self.settings.auto_prune

    @property
    def days(self) -> int:
        return self.settings.retention_days

    def validate(self) -> None:
        if not self.valid:
            raise ValueError("Invalid session retention settings.")


def _decided(data: Mapping[str, object]) -> bool:
    section = data.get("sessions")
    if section is not None and not isinstance(section, dict):
        raise ValueError("Invalid sessions settings")
    return isinstance(section, dict) and "auto_prune" in section


def choice(home: Path, environ: Mapping[str, str]) -> Choice:
    store = ConfigStore(home)
    directory = managed_directory(environ)
    admin = ConfigStore(directory) if directory else None
    managed = admin.user() if admin else {}
    overrides = admin.env().resolve(environ) if admin else {}
    policy_env = {**environ, **overrides}
    env = {**environ, **store.env().resolve(environ), **overrides}
    config = store.load(lookup=env.get, managed=managed, managed_lookup=policy_env.get)
    origin = Origin.USER if _decided(config.user) else Origin.DEFAULT
    if _decided(managed):
        origin = Origin.MANAGED
    settings = config.view(SessionsSection)
    # A misspelled interval must never turn a long retention window into the default 90 days.
    intervals = ("retention_days", "min_interval_hours", "min_vacuum_interval_days")
    valid = all(
        parse_int(config.get(("sessions", key)), -1, lo=0, hi=2**31 - 1) == getattr(settings, key)
        and getattr(settings, key) >= 0 for key in intervals
    )
    archive = parse_float(config.get("sessions.auto_archive_days"), -1, lo=0, hi=2**31 - 1)
    return Choice(origin, settings, valid, archive if archive >= 0 else None)


def _check(owner: ProfileOwner, environ: Mapping[str, str], days: int | None) -> Choice:
    owner.check()
    current = choice(owner.path, environ)
    if current.origin is Origin.MANAGED:
        raise ValueError("Session retention is managed.")
    if days is not None:
        current.validate()
        if current.origin is not Origin.DEFAULT or current.days != days or snoozed(owner.path, time.time()):
            raise ValueError("Another writer changed session retention.")
    return current


def save(owner: ProfileOwner, environ: Mapping[str, str], enabled: bool, *, offered_days: int | None = None) -> None:
    """A delayed prompt may only decide the same, still-unset policy that was shown."""
    def change(doc: Document) -> None:
        current = _check(owner, environ, offered_days)
        if enabled:
            current.validate()
        doc.set(_KEY, enabled)

    owner.check()
    ConfigStore(owner.path).update(change)
    owner.check()
    if choice(owner.path, environ).enabled != enabled:
        raise ValueError("Session retention changed while saving.")
    with contextlib.suppress(OSError):
        (owner.path / _SNOOZE).unlink(missing_ok=True)


def later(owner: ProfileOwner, environ: Mapping[str, str], *, offered_days: int | None = None) -> None:
    """Serialize with an answer in another client without writing config.yaml."""
    owner.check()
    with fs.FileLock.beside(ConfigStore(owner.path).config_path):
        _check(owner, environ, offered_days)
        owner.check()
        fs.write_json(owner.path / _SNOOZE, {"snoozed_until": time.time() + 7 * 86400},
                      mode=0o600, follow_symlinks=False)


def snoozed(home: Path, now: float) -> bool:
    data = fs.read_json(home / _SNOOZE, follow_symlinks=False)
    return isinstance(data, dict) and now < parse_float(data.get("snoozed_until"), 0)
