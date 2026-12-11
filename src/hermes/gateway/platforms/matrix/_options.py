"""The Matrix block of a profile's config and its `MATRIX_*` variables, read once into a value.

Read as `main` read each one: most from the variable first, then the `matrix:` block (`extra`);
some from the variable only (`MATRIX_DM_AUTO_THREAD`, `MATRIX_ALLOW_ROOM_MENTIONS`,
`MATRIX_MAX_MEDIA_BYTES`), `catch_up_window_seconds` from the block only.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from hermes.core.secret import Secret

if TYPE_CHECKING:
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.matrix")

MAX_LEN = 15_000            # `main`'s default and ceiling, in UTF-8 bytes (`Length.UTF8`)
MIN_LEN = 500
MiB = 1024 * 1024
type Scope = Literal["auto", "room", "thread"]
type E2EE = Literal["off", "optional", "required"]


@dataclass(frozen=True, slots=True)
class Options:
    homeserver: str = ""
    token: Secret = field(default_factory=lambda: Secret(""))      # empty (falsy): log in with the password
    user_id: str = ""
    password: Secret = field(default_factory=lambda: Secret(""))
    device_id: str = ""
    proxy: str | None = None
    e2ee: E2EE = "off"
    require_mention: bool = True
    thread_require_mention: bool = False
    free_rooms: frozenset[str] = frozenset()
    allowed_rooms: frozenset[str] = frozenset()
    ignore_users: tuple[re.Pattern[str], ...] = ()
    process_notices: bool = False
    auto_thread: bool = True
    dm_auto_thread: bool = False
    dm_mention_threads: bool = False
    scope: Scope = "auto"
    reactions: bool = True
    room_mentions: bool = False
    max_len: int = MAX_LEN
    max_media: int = 100 * MiB
    catch_up: int = 0
    batch: float = 0.6
    batch_split: float = 2.0

    @classmethod
    def parse(cls, settings: PlatformSettings) -> Options:
        extra = settings.extra

        def first(key: str, env: str, *, blank_is_unset: bool = True) -> Any:
            value = settings.env(env)
            if value is not None and value.strip():
                return value
            raw = extra.get(key)
            return None if raw is None or (blank_is_unset and isinstance(raw, str) and not raw.strip()) else raw

        def truthy(key: str, env: str, default: bool) -> bool:
            raw = first(key, env)
            if raw is None:
                return default
            return raw if isinstance(raw, bool) else str(raw).lower() in ("true", "1", "yes")

        def unless_false(key: str, env: str, default: bool) -> bool:
            raw = first(key, env)
            return default if raw is None else raw if isinstance(raw, bool) else \
                str(raw).lower() not in ("false", "0", "no", "off")

        def env_flag(env: str) -> bool:
            return (settings.env(env) or "").lower() in ("true", "1", "yes")

        scope = str(first("session_scope", "MATRIX_SESSION_SCOPE") or "auto").strip().lower()
        return cls(
            homeserver=str(extra.get("homeserver") or settings.env("MATRIX_HOMESERVER") or "").strip().rstrip("/"),
            token=settings.token or settings.secret("MATRIX_ACCESS_TOKEN") or Secret(""),
            user_id=str(extra.get("user_id") or settings.env("MATRIX_USER_ID") or "").strip(),
            password=settings.secret(None, "password") or settings.secret("MATRIX_PASSWORD") or Secret(""),
            device_id=str(extra.get("device_id") or settings.env("MATRIX_DEVICE_ID") or "").strip(),
            proxy=next((settings.env(n) for n in ("MATRIX_PROXY", "HTTPS_PROXY", "https_proxy", "ALL_PROXY",
                                                    "all_proxy") if settings.env(n)), None),
            e2ee=_e2ee(extra, settings.env("MATRIX_E2EE_MODE"), settings.env("MATRIX_ENCRYPTION")),
            require_mention=unless_false("require_mention", "MATRIX_REQUIRE_MENTION", True),
            thread_require_mention=unless_false("thread_require_mention", "MATRIX_THREAD_REQUIRE_MENTION", False),
            free_rooms=_ids(first("free_response_rooms", "MATRIX_FREE_RESPONSE_ROOMS", blank_is_unset=False)),
            allowed_rooms=_ids(first("allowed_rooms", "MATRIX_ALLOWED_ROOMS", blank_is_unset=False)),
            ignore_users=_patterns(first("ignore_user_patterns", "MATRIX_IGNORE_USER_PATTERNS")),
            process_notices=truthy("process_notices", "MATRIX_PROCESS_NOTICES", False),
            auto_thread=truthy("auto_thread", "MATRIX_AUTO_THREAD", True),
            dm_auto_thread=env_flag("MATRIX_DM_AUTO_THREAD"),
            dm_mention_threads=truthy("dm_mention_threads", "MATRIX_DM_MENTION_THREADS", False),
            scope=scope if scope in ("auto", "room", "thread") else "auto",  # type: ignore[arg-type]
            reactions=str(first("reactions", "MATRIX_REACTIONS") or "true").lower() not in ("false", "0", "no"),
            room_mentions=env_flag("MATRIX_ALLOW_ROOM_MENTIONS"),
            max_len=_length(first("max_message_length", "MATRIX_MAX_MESSAGE_LENGTH")),
            max_media=_int(settings.env("MATRIX_MAX_MEDIA_BYTES"), 100 * MiB),
            catch_up=max(0, min(86_400, _int(extra.get("catch_up_window_seconds"), 0))),
            batch=_seconds(settings.env("HERMES_MATRIX_TEXT_BATCH_DELAY_SECONDS"), 0.6),
            batch_split=_seconds(settings.env("HERMES_MATRIX_TEXT_BATCH_SPLIT_DELAY_SECONDS"), 2.0),
        )


def _e2ee(extra: Mapping[str, Any], mode: str | None, legacy: str | None) -> E2EE:
    explicit = extra.get("e2ee_mode") or mode
    if explicit:
        raw = str(explicit).strip().lower()
        if raw in ("required", "require", "true", "1", "yes", "on"):
            return "required"
        return "optional" if raw in ("optional", "prefer", "preferred") else "off"
    enabled = extra.get("encryption", (legacy or "").lower() in ("true", "1", "yes"))
    return "required" if enabled else "off"


def _ids(raw: object) -> frozenset[str]:
    parts = raw if isinstance(raw, list | tuple | set) else str(raw).split(",") if raw is not None else ()
    return frozenset(str(part).strip() for part in parts if str(part).strip())


def _patterns(raw: object) -> tuple[re.Pattern[str], ...]:
    found: list[re.Pattern[str]] = []
    for pattern in sorted(_ids(raw)):
        try:
            found.append(re.compile(pattern))
        except re.error as error:
            log.warning("Matrix: ignoring invalid MATRIX_IGNORE_USER_PATTERNS entry %r: %s", pattern, error)
    return tuple(found)


def _length(raw: Any) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return MAX_LEN
    return max(MIN_LEN, min(value, MAX_LEN))


def _int(raw: Any, default: int) -> int:
    try:
        return int(raw) if raw not in (None, "") else default
    except (TypeError, ValueError, OverflowError):
        return default


def _seconds(raw: str | None, default: float) -> float:
    try:
        return float(raw) if raw else default
    except ValueError:
        return default
