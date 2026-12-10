"""Facade over ``hermes_core.clock`` for code not yet moved to it, plus the configured-timezone
lookup (``HERMES_TIMEZONE``, then ``timezone`` in the active profile's config.yaml).

``now()`` is always in a real IANA zone with its DST rules: the configured one, else the host's
(``hermes_core.clock.host_zone``). It used to fall back to ``datetime.now().astimezone()``, a fixed
UTC offset, so a schedule computed from it put a 9:00 cron job at 10:00 after spring-forward
(CRON-1). ``get_timezone()`` still returns None and ``get_timezone_name()`` ``""`` when nothing is
configured: the system prompt names a configured zone only, and a child given ``TZ=""`` inherits
the host's.
"""

import logging
import os
import threading
from datetime import datetime, tzinfo

from hermes_constants import get_config_path
from hermes_core import clock as _clock

logger = logging.getLogger(__name__)

# Keyed by timezone *source* identity: this process can serve several profiles, so one unkeyed
# global would leak the first profile's zone into later profile-scoped work. Entries are
# published under the lock as one ``identity -> (name, zone)`` value.
_cache_lock = threading.Lock()
_tz_cache: dict[tuple[str, str], tuple[str, tzinfo | None]] = {}

deadline_clock = _clock.deadline_clock
safe_strftime = _clock.safe_strftime
_repair_surrogates = _clock._repair_surrogates


def _env_timezone() -> str:
    """``HERMES_TIMEZONE`` when it may speak for the active profile. Under the multiplexed
    gateway the env var holds only the DEFAULT profile's value (bridged from its config.yaml at
    startup), so every routed profile must read its own config.yaml instead."""
    from agent.secret_scope import is_multiplex_active  # lazy: secret_scope pulls in more than a clock needs

    if is_multiplex_active():
        return ""
    return os.getenv("HERMES_TIMEZONE", "").strip()


def _timezone_cache_identity() -> tuple[str, str]:
    tz_env = _env_timezone()
    return ("environment", tz_env) if tz_env else ("config", str(get_config_path()))


def _resolve_timezone_name() -> str:
    """Read the configured IANA timezone string (or ``""``). Does file I/O — callers cache."""
    tz_env = _env_timezone()
    if tz_env:
        return tz_env
    try:
        # Prefer the shared cached effective-config loader (mtime-keyed + libyaml, managed overlay
        # included so an administrator can pin ``timezone``): a direct safe_load of a large
        # config.yaml costs ~100 ms and this ran inside the FIRST system prompt build. The bare
        # parse through the config backend is the fallback when the effective loader cannot be
        # imported (any failure there lands in the outer except: no configured timezone).
        try:
            from hermes_cli.config_effective import load_user_config_effective
            cfg = load_user_config_effective(get_config_path())
        except Exception:
            from hermes_cli.config_backend import config_exists, read_config_doc
            config_path = get_config_path()
            cfg = (read_config_doc(config_path) or {}) if config_exists(config_path) else {}
        if cfg:
            tz_cfg = cfg.get("timezone", "")
            if isinstance(tz_cfg, str) and tz_cfg.strip():
                return tz_cfg.strip()
    except Exception:
        pass
    return ""


def _timezone_entry() -> tuple[str, tzinfo | None]:
    """Cached ``(configured name, configured zone or None)`` for the active profile."""
    cache_identity = _timezone_cache_identity()
    with _cache_lock:
        entry = _tz_cache.get(cache_identity)
        if entry is not None:
            return entry
    name = _resolve_timezone_name()  # config file I/O outside the lock; first writer wins
    zone = None
    if name:
        try:
            zone = _clock.named_zone(name)
        except _clock.UnknownZone as exc:
            logger.warning("Invalid timezone '%s': %s. Falling back to server local time.", name, exc)
    with _cache_lock:
        return _tz_cache.setdefault(cache_identity, (name, zone))


def get_timezone() -> tzinfo | None:
    """The active profile's configured zone, or None (the host's)."""
    return _timezone_entry()[1]


def get_timezone_name() -> str:
    """The active profile's configured IANA timezone string, or ``""`` (inherit the host's)."""
    return _timezone_entry()[0]


def reset_cache() -> None:
    """Clear the cached timezone so the next call re-resolves it (after config/env changes)."""
    with _cache_lock:
        _tz_cache.clear()


def now() -> datetime:
    """Current time, aware, in the active profile's configured zone, else the host's (a real zone,
    never a fixed offset)."""
    return _clock.now(get_timezone())
