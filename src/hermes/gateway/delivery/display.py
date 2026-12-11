"""What a chat sees besides the answer, per platform: `main`'s display settings, resolved once.

Order, first set value wins (`main`'s `gateway/display_config.py`): the user's
`display.platforms.<platform>.<key>`, then (for `tool_progress` only) the older
`display.tool_progress_overrides.<platform>`, then the user's `display.<key>`, then the platform's
defaults (its `PlatformSpec.tier` with its `PlatformSpec.display` on top), then the global default.
Only the user's own file counts, so the defaults every profile carries never mask a platform's.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core.scalars import parse_bool
from hermes.gateway.delivery.render import ProcessNotices, process_notices

GLOBAL: Mapping[str, Any] = {
    "tool_progress": "all", "tool_progress_grouping": "accumulate", "show_reasoning": False,
    "tool_preview_length": 0, "interim_assistant_messages": True, "long_running_notifications": True,
    "busy_ack_detail": True, "busy_steer_ack_enabled": True, "cleanup_progress": False,
    "suppress_warning_notifications": False,
}
_HIGH: Mapping[str, Any] = {
    "tool_progress": "all", "show_reasoning": False, "tool_preview_length": 40, "interim_assistant_messages": True,
    "long_running_notifications": True, "busy_ack_detail": True,
}
_LOW: Mapping[str, Any] = {**_HIGH, "tool_progress": "off", "interim_assistant_messages": False,
                           "long_running_notifications": False, "busy_ack_detail": False}
TIERS: Mapping[str, Mapping[str, Any]] = {
    "high": _HIGH, "medium": {**_HIGH, "tool_progress": "new"}, "low": _LOW,
    "minimal": {**_LOW, "tool_preview_length": 0},
}
_PROGRESS = ("off", "new", "all", "verbose", "log")


@dataclass(frozen=True, slots=True)
class Display:
    tool_progress: str = "all"          # off | new | all | verbose | log
    grouping: str = "accumulate"        # accumulate: one message edited | separate: one per tool
    preview_length: int = 40
    interim: bool = True                # model text before a tool call is its own message
    long_running: bool = True
    busy_ack_detail: bool = True
    steer_ack: bool = True
    cleanup_progress: bool = False
    show_reasoning: bool = False
    suppress_warnings: bool = False     # warnings about a turn (a retried model call) stay out of the chat
    progress_notices: bool = False      # `compression.progress_notices`: compaction lines reach the chat
    processes: ProcessNotices = "concise"   # `display.background_process_notifications`


def resolve(user: Mapping[str, Any], platform: str, tier: str, overrides: Mapping[str, Any],
            environ: Mapping[str, str] | None = None) -> Display:
    """*environ*: the profile's variables (`HERMES_BACKGROUND_NOTIFICATIONS`)."""
    display = _map(user.get("display"))
    own = _map(_map(display.get("platforms")).get(platform))
    legacy = _map(display.get("tool_progress_overrides"))
    defaults = {**GLOBAL, **TIERS.get(tier, {}), **overrides}

    def value(key: str) -> Any:
        if own.get(key) is not None:
            return own[key]
        if key == "tool_progress" and legacy.get(platform) is not None:
            return legacy[platform]
        return display[key] if display.get(key) is not None else defaults[key]

    progress = value("tool_progress")
    progress = ("all" if progress else "off") if isinstance(progress, bool) else str(progress).lower()
    grouping = str(value("tool_progress_grouping")).lower()
    try:
        preview = max(0, int(value("tool_preview_length")))
    except (TypeError, ValueError):
        preview = 40
    return Display(
        tool_progress=progress if progress in _PROGRESS else str(defaults["tool_progress"]),
        grouping=grouping if grouping in ("accumulate", "separate") else "accumulate",
        preview_length=preview,
        interim=parse_bool(value("interim_assistant_messages"), default=True),
        long_running=parse_bool(value("long_running_notifications"), default=True),
        busy_ack_detail=parse_bool(value("busy_ack_detail"), default=True),
        steer_ack=parse_bool(value("busy_steer_ack_enabled"), default=True),
        cleanup_progress=parse_bool(value("cleanup_progress"), default=False),
        show_reasoning=parse_bool(value("show_reasoning"), default=False),
        suppress_warnings=parse_bool(value("suppress_warning_notifications"), default=False),
        progress_notices=parse_bool(_map(user.get("compression")).get("progress_notices"), default=False),
        processes=process_notices(display, environ or {}),
    )


def _map(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}
