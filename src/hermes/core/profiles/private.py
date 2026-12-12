"""Runtime ownership and shared logins stay out of clones and portable profiles."""

import re
from collections.abc import Iterable
from pathlib import Path

# HERMES_SHARED_AUTH_DIR may place this store anywhere in a home. Include
# lock files, writer backups and partial writes under the same name.
_SHARED = re.compile(r"\.?(?:nous_auth|guest_handoff)\.(?:json|lock)(?:\..+)?", re.IGNORECASE)

# A clone must never inherit a running process's leases, endpoint tokens or browser identity.
_RUNTIME = {
    ".": {"gateway.pid", "gateway_state.json", "gateway.lock", "gateway.lock.lock", "gateway.lock.lease",
          "gateway.parked", "gateway.restart", "processes.json"},
    "shared": set(),
    "rpc": {"endpoint.json", "endpoint.json.lock", "busy"},
    "gateway": {"loopback.json", "loopback.json.lock"},
    "bot-desktop": {"launcher.pid", "env", "rfb.sock", "lease.json", "lease.lock"},
    "bot-desktop/browser-profile": {"devtoolsactiveport", "singletonlock", "singletoncookie", "singletonsocket"},
    "runtime": {"provider-plugins"},
}


def shared_login(name: str) -> bool:
    return _SHARED.fullmatch(name) is not None


def runtime(home: Path, directory: Path, entries: Iterable[str]) -> set[str]:
    """Match known locations relative to the home. Never follow a linked
    runtime directory to remove files that belong to another agent."""
    folder = directory.relative_to(home).as_posix().casefold()
    if folder not in _RUNTIME:
        return set()
    skipped = set()
    for entry in entries:
        name = entry.casefold()
        if name in _RUNTIME[folder] or ((Path(folder) / name).as_posix() in _RUNTIME
                                        and (directory / entry).is_symlink()):
            skipped.add(entry)
    return skipped
