"""Point-in-time copies of `config.yaml` in `backups/config/`, one naming scheme, a bounded count.

`config.yaml.<reason>.<YYYYmmdd-HHMMSS>` (the names `main` writes and reads). The copy that matters
most is `good`: the bytes of the last file that parsed. `ConfigStore` keeps one on each new content
it parses, so a process started after the user broke the YAML runs on their last good settings
(their `approvals.deny` rules included) instead of on the defaults (`main` de2d6a1b93, #31188).

A copy equal to the newest one for its reason is skipped; only the newest `KEEP` per reason stay,
except that for `good` one older copy at least twice the size of every kept one survives, so an
editor that saved a truncated file five times cannot rotate the last full config away. A copy is
owner-only (it holds what `config.yaml` holds). A failed copy is logged, never raised: it must not
stop the read or the write it accompanies.
"""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Final

from hermes.core import layout
from hermes.core.fs import atomic_write
from hermes.core.layout import HomePath

KEEP: Final = 5
_LARGE_MIN_BYTES: Final = 1024

log = logging.getLogger("hermes.core.config")


def copies(config_path: Path, reason: str) -> list[Path]:
    """The copies kept for *reason*, newest first."""
    root = layout.config_backups(config_path.parent)
    prefix = f"{config_path.name}.{reason}."
    try:
        found = [p for p in root.iterdir() if p.name.startswith(prefix) and p.is_file() and not p.is_symlink()]
    except OSError:
        return []
    return sorted(found, key=lambda p: p.name, reverse=True)


def newest(config_path: Path, reason: str) -> Path | None:
    found = copies(config_path, reason)
    return found[0] if found else None


def keep_copy(config_path: Path, reason: str, raw: bytes, *, keep: int = KEEP) -> HomePath | None:
    """Keep *raw* (the bytes of *config_path*) as the newest copy for *reason*; None when it was
    empty, equal to the newest copy, or could not be written."""
    if not raw:
        return None
    try:
        existing = copies(config_path, reason)
        if existing and existing[0].read_bytes() == raw:
            return None
        root = layout.config_backups(config_path.parent)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        dest = layout.home_path(root, f"{config_path.name}.{reason}.{time.strftime('%Y%m%d-%H%M%S')}")
        if os.path.lexists(dest):
            return None  # one copy per second and reason; never write through a planted link
        atomic_write(dest, raw, mode=0o600)
        _prune([dest, *existing], reason, keep)
        return dest
    except OSError as error:
        log.warning("Could not keep a copy of %s (%s): %s", config_path, reason, error)
        return None


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _prune(kept: list[Path], reason: str, keep: int) -> None:
    stale = kept[keep:]
    spared = None
    if reason == "good" and stale:
        threshold = max(_LARGE_MIN_BYTES, 2 * max(_size(p) for p in kept[:keep]))
        large = [p for p in stale if _size(p) >= threshold]
        spared = max(large, key=lambda p: (_size(p), p.name)) if large else None
    for path in stale:
        if path != spared:
            path.unlink(missing_ok=True)
