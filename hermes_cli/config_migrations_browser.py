"""AGENT_BROWSER_* settings a home's .env still holds for agent-browser, which left Hermes. The v52
step moves them into ``browser.*``; a config.yaml stamped outside the ladder (its first stamp) skips
that step for good, so it takes the move here, from the same step."""

from __future__ import annotations

from pathlib import Path

from hermes_cli.config_migrations import browser_context
from hermes_constants import get_hermes_home
from hermes_core.config.migrations import Migrated, migrate

_BROWSER_STEP = 52
# Retired by the same step, but not part of the env move: adoption leaves them to the ladder.
_RETIRED_KEYS = ("backend", "extension_control")


def _env_move(home: Path, config: dict) -> Migrated:
    """The v52 step alone over *config*'s browser section: stamped just below it, stopped at it, and
    given only the browser facts (no defaults, so a moved value equal to one still counts)."""
    browser = config.get("browser")
    section = {k: v for k, v in browser.items() if k not in _RETIRED_KEYS} if isinstance(browser, dict) else {}
    return migrate({"_config_version": _BROWSER_STEP - 1, "browser": section}, browser_context(home),
                   target=_BROWSER_STEP)


def agent_browser_env_pending() -> bool:
    """The active home's config.yaml would still take AGENT_BROWSER_* settings from its .env."""
    from hermes_cli.config import read_raw_config

    return bool(_env_move(get_hermes_home(), read_raw_config()).added)


def adopt_agent_browser_env(home, config: dict, *, pinned_out: list[str] | None = None) -> list[str]:
    """*config* is about to give *home* its first ``_config_version`` outside the ladder: move its
    AGENT_BROWSER_* settings into *config* now. Returns what moved; a relative profile pinned to an
    absolute directory is a note the user must read, into *pinned_out* or the startup notices."""
    moved = _env_move(Path(home), config)
    if not moved.added:
        return []
    browser = config.get("browser")
    config["browser"] = {**(browser if isinstance(browser, dict) else {}), **moved.doc["browser"]}
    if pinned_out is not None:
        pinned_out.extend(moved.startup_notices)
    else:
        from hermes_cli.left_core_migration import defer_startup_notice

        for note in moved.startup_notices:
            defer_startup_notice(note, home=Path(home))
    return list(moved.added)
