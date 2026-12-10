"""Hermes logging as the rest of the tree calls it; the work is `hermes_core.log`.

This module supplies what layer 0 may not import: `logging.*` from the home's config.yaml, the
redacting formatter from `agent.redact`, the managed-install file mode, and on Windows
concurrent-log-handler (stdlib rotation renames the file, which fails with WinError 32 while any
other Hermes process appends to it).
"""

from __future__ import annotations

import functools
import logging
import os
import sys
import threading
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from hermes_core import log
from hermes_core.home import Home
from hermes_core.home import current as current_home
from hermes_core.log import (
    COMPONENT_PREFIXES,
    DisplayNameFormatter,
    canonical_logger_name,
    clear_session_context,
    display_record,
    set_session_context,
)
from hermes_core.log import safe_stderr as _safe_stderr
from hermes_core.log import session_context as _session_context

__all__ = [
    "COMPONENT_PREFIXES", "DisplayNameFormatter", "_safe_stderr", "_session_context", "canonical_logger_name",
    "clear_session_context", "display_record", "drain_log_queue", "enable_profile_log_routing",
    "redact_detached_stdio", "release_profile_log_handlers", "set_session_context", "setup_logging",
    "setup_verbose_logging",
]


def setup_logging(*, hermes_home: str | os.PathLike[str] | None = None, log_level: str | None = None,
                  max_size_mb: float | None = None, backup_count: int | None = None,
                  mode: str | None = None) -> Path:
    """Log for *hermes_home* (default: the current home) and return its `logs/` directory;
    idempotent. agent.log's level and rotation come from the arguments, else config.yaml
    `logging.level` / `max_size_mb` / `backup_count`, else INFO, 5 MB, 3; the first call fixes
    them. `mode="gateway"` adds gateway.log, `mode="gui"` gui.log."""
    home = Home.at(hermes_home) if hermes_home is not None else current_home()
    if not log.is_set_up(home):
        # Every home dir is made through this one helper: it refuses a dead named profile and
        # grants the user's ACL when an elevated Windows process creates it.
        from hermes_constants import mkdir_under_hermes_home

        mkdir_under_hermes_home(home.path / log.LOGS_DIR)
    from agent.redact import RedactingFormatter

    if log.is_set_up():
        return log.setup(home, log.log_files(mode), RedactingFormatter(log.FORMAT))
    config = _logging_config(home)
    level = _level(log_level or config.get("level"))
    files = log.log_files(mode, level=level, max_bytes=int(_positive(max_size_mb or config.get("max_size_mb"), 5) * log.MB),
                          backups=int(_positive(backup_count or config.get("backup_count"), 3)))
    opener, fallback_reason = _opener()
    logs = log.setup(home, files, RedactingFormatter(log.FORMAT), root_level=level, opener=opener)
    if fallback_reason:  # after setup, so the warning lands in the files it is about
        logging.getLogger("hermes_logging").warning(
            "concurrent-log-handler unavailable on this Windows install (%s); "
            "file logging fell back to stdlib rotation without rollover.", fallback_reason)
    return logs


def _logging_config(home: Home) -> dict[str, Any]:
    try:
        from hermes_cli.config_effective import load_user_config_effective

        config = load_user_config_effective(home.path / "config.yaml")
    except Exception:  # health: allow BLE001 -- logging comes up on an unreadable config, with defaults
        return {}
    section = config.get("logging") if isinstance(config, dict) else None
    return section if isinstance(section, dict) else {}


def _level(raw: object) -> int:
    if isinstance(raw, str):
        return logging.getLevelNamesMapping().get(raw.strip().upper(), logging.INFO)
    return logging.INFO


def _positive(raw: object, default: float) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw <= 0:
        return default
    return float(raw)


def _opener() -> tuple[log.Opener, str]:
    """The file opener for this host and, on Windows without a working portalocker, why it fell back."""
    if sys.platform == "win32":
        try:
            return _concurrent_opener(), ""
        except Exception as error:  # health: allow BLE001 -- any failure means no cross-process lock here
            # Without the lock every concurrent-log-handler write fails, so use stdlib with rollover
            # off: a rename under another process's open handle is the WinError 32 the lock avoids.
            return (lambda path, spec: log.rotating_file(path, replace(spec, max_bytes=0, backups=0))), repr(error)
    from hermes_cli.config import is_managed

    # A managed install (NixOS) shares a setgid state dir: its logs must be group-writable.
    return functools.partial(log.rotating_file, mode=0o660 if is_managed() else None), ""


if sys.platform == "win32":

    def _concurrent_opener() -> log.Opener:
        """concurrent-log-handler, after proving portalocker can lock here (a bundle whose pywin32
        .pth never ran imports it but fails every lock, and the handler would drop every record)."""
        import tempfile

        import portalocker
        from concurrent_log_handler import ConcurrentRotatingFileHandler

        fd, probe = tempfile.mkstemp(prefix="hermes-portalocker-")
        try:
            with os.fdopen(fd, "r+b") as stream:
                portalocker.lock(stream, portalocker.LOCK_EX)
                portalocker.unlock(stream)
        finally:
            os.unlink(probe)

        class Concurrent(ConcurrentRotatingFileHandler):
            def handleError(self, record: logging.LogRecord) -> None:
                error = sys.exc_info()[1]
                if isinstance(error, RuntimeError) and "Cannot acquire lock after 20 attempts" in str(error):
                    _warn_lock_timeout_once()
                    return
                super().handleError(record)

        return lambda path, spec: Concurrent(str(path), maxBytes=spec.max_bytes, backupCount=spec.backups,
                                             encoding="utf-8")


_lock_timeout_warned = threading.Event()


def _warn_lock_timeout_once() -> None:
    """Desktop shows a slash worker's stderr in the chat, so the timeout is said once, in the log."""
    if _lock_timeout_warned.is_set():
        return
    _lock_timeout_warned.set()
    logging.getLogger("hermes_logging").warning(
        "concurrent-log-handler timed out acquiring the cross-process log lock; this and later records "
        "were dropped (the Desktop slash-worker surface stays clean, but file logging is degraded).")


def _home(path: str | os.PathLike[str] | tuple[Any, str | os.PathLike[str]]) -> Home:
    raw = path[1] if isinstance(path, tuple) else path
    return Home.at(os.path.expanduser(os.fspath(raw)))


def enable_profile_log_routing(profile_homes: Iterable[Any]) -> bool:
    """Records bound to each of *profile_homes* (paths or `(name, path)` pairs) go to that home's
    own files; their redaction policy is read now, so formatting never reads config. False below
    two homes or before `setup_logging`."""
    homes = {home.key: home for home in map(_home, profile_homes)}
    if len(homes) < 2:
        return False
    from agent.redact import resolve_profile_policy

    for home in homes.values():
        resolve_profile_policy(home.path)
    return log.serve(homes.values())


def release_profile_log_handlers(profile_home: str | os.PathLike[str]) -> int:
    """Close this process's log files under a profile before it is removed; returns how many."""
    return log.release(_home(profile_home))


def drain_log_queue(timeout: float = 1.0) -> None:
    """Wait at most *timeout* for queued records to reach their files (hard-exit paths)."""
    log.flush(timeout)


def redact_detached_stdio() -> None:
    """Redact a detached process's stdout and stderr: they are its persisted log."""
    from agent.redact import redact_sensitive_text

    log.redact_stdio(redact_sensitive_text)


def setup_verbose_logging() -> None:
    """DEBUG on stderr for `--verbose`."""
    from agent.redact import RedactingFormatter

    log.verbose(RedactingFormatter(log.VERBOSE_FORMAT, datefmt="%H:%M:%S"))
