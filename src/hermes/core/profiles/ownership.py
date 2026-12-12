"""Host ownership of a profile whose backend a plugin runs elsewhere.

A marker is a durable handoff, independent of the plugin process. Read it
again on admission so a running host notices both handoff and release.
Inventory can ask about ownership without running the profile or reading
its secrets.
"""

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from hermes.core.home import PROFILE_ID_RE, PROFILES_DIR, Home

FOLDER = "profiles_run_elsewhere"


@dataclass(frozen=True, slots=True)
class Marker:
    profile: str
    path: Path
    folder_error: str | None = None

    def plugin(self) -> str | None:
        """Metadata is optional. Even an empty, broken or unreadable marker counts."""
        if self.folder_error is not None:
            return None
        try:
            info = self.path.lstat()
            if not stat.S_ISREG(info.st_mode):
                return None
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(self.path, flags), "rb") as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    return None
                data = json.loads(stream.read(65536).decode("utf-8-sig"))
        except (OSError, ValueError, RecursionError):
            return None
        owner = data.get("plugin") if isinstance(data, dict) else None
        return owner if isinstance(owner, str) and owner.strip() and owner.isprintable() else None

    def message(self) -> str:
        if self.folder_error is not None:
            return (f"Hermes cannot read {self.path.parent} ({self.folder_error}), so it cannot tell "
                    f"whether a plugin runs profile '{self.profile}' elsewhere. It does not run the "
                    "profile on this host until it can read that folder.")
        owner = self.plugin()
        if owner is None:
            return (f"Profile '{self.profile}' runs elsewhere: a plugin runs its backend (its marker "
                    f"{self.path} could not be read), so Hermes does not run it on this host. Use the "
                    "profile from the Hermes desktop app, or turn this off in the plugin (or delete the "
                    "marker) to run it here.")
        return (f"Profile '{self.profile}' runs elsewhere: the '{owner}' plugin runs its backend, "
                "so Hermes does not run it on this host. Use the profile from the Hermes desktop app, "
                f"or turn this off in the '{owner}' plugin to run it here. If that plugin is no "
                f"longer installed or no longer loads, deleting {self.path} lets Hermes run the profile "
                "on this host again; do not delete it while the plugin still runs the profile.")

    def keys_note(self) -> str:
        if self.folder_error is not None:
            return (f"Hermes cannot read {self.path.parent}, so it reads no profile's .env keys on this "
                    "host: they show as not set here.")
        plugin = self.plugin()
        owner = f"the '{plugin}' plugin runs" if plugin else "a plugin runs"
        return (f"Profile '{self.profile}' runs elsewhere ({owner} its backend): Hermes does not read "
                "its .env keys on this host, so they show as not set here.")


def _location(path: Path) -> tuple[Path, str]:
    name = path.name.lower()
    if path.parent.name == PROFILES_DIR and name != "default" and PROFILE_ID_RE.fullmatch(name):
        return path.parent.parent, name
    return path, "default"


def marker(home: Home | Path) -> Marker | None:
    """Match direct and resolved names first, then other names for the same directory."""
    path = home.path if isinstance(home, Home) else home
    locations = [_location(path)]
    try:
        resolved = _location(path.resolve())
        if resolved != locations[0]:
            locations.append(resolved)
    except (OSError, RuntimeError):
        pass
    roots: dict[Path, list[str]] = {}
    for root, profile in locations:
        roots.setdefault(root, []).append(profile)
    aliases: list[tuple[Path, Marker]] = []
    for root, profiles in roots.items():
        folder = root / FOLDER
        try:
            files = os.listdir(folder)
        except (FileNotFoundError, PermissionError):
            # The plugin's backend is deliberately denied access to the marker folder.
            continue
        except OSError as error:
            return Marker(profiles[0], folder / f"{profiles[0]}.json", str(error))
        for profile in profiles:
            if f"{profile}.json" in files:
                return Marker(profile, folder / f"{profile}.json")
        for filename in sorted(files):
            name = filename.removesuffix(".json")
            if name == filename or not PROFILE_ID_RE.fullmatch(name):
                continue
            other = root if name == "default" else root / PROFILES_DIR / name
            aliases.append((other, Marker(name, folder / filename)))
    if aliases:
        try:
            target = path.stat()
        except OSError:
            return None
        if stat.S_ISDIR(target.st_mode) and target.st_ino:
            for other, entry in aliases:
                try:
                    if os.path.samestat(target, other.stat()):
                        return entry
                except OSError:
                    continue
    return None


class RunsElsewhere(RuntimeError):
    """A profile may be listed here, but its backend belongs to a plugin."""


def require_local(home: Home | Path | ProfileOwner) -> None:
    if isinstance(home, ProfileOwner):
        if reason := home.problem():
            raise RunsElsewhere(reason)
    elif claimed := marker(home):
        raise RunsElsewhere(claimed.message())


def _directory(path: Path) -> tuple[int, int] | None:
    try:
        info = path.stat()
    except OSError:
        return None
    return (info.st_dev, info.st_ino) if stat.S_ISDIR(info.st_mode) and info.st_ino else None


@dataclass(frozen=True, slots=True)
class ProfileOwner:
    """Bind work that outlives one call to the original profile directory and local backend."""

    path: Path
    identity: tuple[int, int] | None

    @classmethod
    def bind(cls, path: Path) -> ProfileOwner:
        return cls(path, _directory(path))

    def problem(self) -> str | None:
        if claimed := marker(self.path):
            return claimed.message()
        if self.identity is None or _directory(self.path) != self.identity:
            return "The profile folder changed. Reopen the profile and try again."
        return None

    def check(self) -> None:
        if reason := self.problem():
            raise ValueError(reason)
