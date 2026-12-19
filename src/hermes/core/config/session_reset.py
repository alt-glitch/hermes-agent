"""Configs that still declare an idle or daily `session_reset` (`main` hermes_cli/session_reset_retirement.py).

Core stopped rotating gateway conversations on timers (`main` 1d5d059410) and reads nothing under `session_reset`.
A household that relied on it silently gets conversations that never end and a bill that grows with them, so the
gateway's start-up and `hermes doctor` say so. The `hermes-session-reset-policy` plugin reads the top-level block
unchanged, which is why this reports and never rewrites or drops the key."""

from collections.abc import Mapping

PLUGIN = "hermes-session-reset-policy"
_TIMED = frozenset({"idle", "daily", "both"})


def retired_policy(config: Mapping[str, object]) -> tuple[str, str] | None:
    """`(config path, mode)` of a timed `session_reset` the config still declares, the top-level block or the
    `gateway:` form the old loader also read; else None."""
    gateway = config.get("gateway")
    nested = gateway.get("session_reset") if isinstance(gateway, Mapping) else None
    for path, block in (("session_reset", config.get("session_reset")), ("gateway.session_reset", nested)):
        if isinstance(block, Mapping):
            mode = str(block.get("mode") or "").strip().lower()
            if mode in _TIMED:
                return path, mode
    return None


def plugin_enabled(config: Mapping[str, object]) -> bool:
    plugins = config.get("plugins")
    enabled = plugins.get("enabled") if isinstance(plugins, Mapping) else None
    return isinstance(enabled, list) and PLUGIN in enabled


def notice(key: str, mode: str) -> str:
    """`main`'s words for the timed policy at config *key* (`session_reset` or `gateway.session_reset`)."""
    move = "" if key == "session_reset" else " (move the block to top-level session_reset first)"
    return (f"{key}.mode: {mode} is no longer applied: gateway conversations reset only on /new or /reset. "
            f"To keep idle/daily resets, run `hermes plugins install {PLUGIN}`{move}.")
