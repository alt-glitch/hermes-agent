"""Facts the Desktop app reports about itself (`shared_metrics.desktop_*`), as closed counters.

The renderer counts on its side and sends finished facts; every value here is one of `main`'s
closed sets (`shared_metrics_contract.py`, the v5 desktop block), so a word the renderer did not
mean cannot be recorded. Friction details are checked against their own kind's set.
"""

import enum
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from hermes.telemetry.contract import ActiveMinutes, Counter, Metric, Size


class FeatureArea(enum.StrEnum):
    """A Desktop area the person opened (`main`'s `DESKTOP_FEATURE_AREAS`)."""

    AGENTS = "agents"
    APPEARANCE_ART_CUSTOM = "appearance_art_custom"
    APPEARANCE_ART_DEFAULT = "appearance_art_default"
    APPEARANCE_ART_NONE = "appearance_art_none"
    APPEARANCE_MODE_AUTO = "appearance_mode_auto"
    APPEARANCE_MODE_DARK = "appearance_mode_dark"
    APPEARANCE_MODE_LIGHT = "appearance_mode_light"
    ARTIFACTS = "artifacts"
    BOT_MODE = "bot_mode"
    BROWSER_PANE = "browser_pane"
    CAPABILITIES = "capabilities"
    CLASSIC_SIDEBAR = "classic_sidebar"
    COMMAND_CENTER = "command_center"
    COMMAND_PALETTE = "command_palette"
    CRON = "cron"
    EXTENSION_PAGE = "extension_page"
    FILE_PANE = "file_pane"
    FIND_IN_PAGE = "find_in_page"
    INTERFACE_MODE_ADVANCED = "interface_mode_advanced"
    INTERFACE_MODE_SIMPLE = "interface_mode_simple"
    KANBAN = "kanban"
    MESSAGING = "messaging"
    MODEL_PICKER = "model_picker"
    OTHER = "other"
    PROFILES = "profiles"
    PROJECTS = "projects"
    REVIEW_PANE = "review_pane"
    SESSION_IMPORT = "session_import"
    SESSION_PICKER = "session_picker"
    SESSION_SEARCH = "session_search"
    SESSION_SWITCHER = "session_switcher"
    SETTINGS_ABOUT = "settings_about"
    SETTINGS_BILLING = "settings_billing"
    SETTINGS_CONFIG_ADVANCED = "settings_config_advanced"
    SETTINGS_CONFIG_APPEARANCE = "settings_config_appearance"
    SETTINGS_CONFIG_BROWSER = "settings_config_browser"
    SETTINGS_CONFIG_CHAT = "settings_config_chat"
    SETTINGS_CONFIG_MEMORY = "settings_config_memory"
    SETTINGS_CONFIG_MODEL = "settings_config_model"
    SETTINGS_CONFIG_SAFETY = "settings_config_safety"
    SETTINGS_CONFIG_VOICE = "settings_config_voice"
    SETTINGS_CONFIG_WORKSPACE = "settings_config_workspace"
    SETTINGS_GATEWAY = "settings_gateway"
    SETTINGS_KEYBINDS = "settings_keybinds"
    SETTINGS_KEYS = "settings_keys"
    SETTINGS_NOTIFICATIONS = "settings_notifications"
    SETTINGS_OTHER = "settings_other"
    SETTINGS_PROVIDERS = "settings_providers"
    SETTINGS_SESSIONS = "settings_sessions"
    SETTINGS_VAULT = "settings_vault"
    SIDEBAR_MESSAGING_ELIGIBLE = "sidebar_messaging_eligible"
    SIDEBAR_MESSAGING_HIDDEN = "sidebar_messaging_hidden"
    SIDEBAR_MESSAGING_TOOLTIP_SHOWN = "sidebar_messaging_tooltip_shown"
    SIMPLIFIED_SIDEBAR = "simplified_sidebar"
    SKINS = "skins"
    STARMAP = "starmap"
    TERMINAL_PANE = "terminal_pane"
    VOICE_CONVERSATION = "voice_conversation"
    VOICE_DICTATION = "voice_dictation"
    VOICE_READ_ALOUD_ON = "voice_read_aloud_on"
    VOICE_READ_ALOUD_PLAYED = "voice_read_aloud_played"
    VOICE_WAKE_WORD_FIRED = "voice_wake_word_fired"
    VOICE_WAKE_WORD_ON = "voice_wake_word_on"
    WEBHOOKS = "webhooks"


@dataclass(frozen=True, slots=True)
class DesktopFeatureUse(Counter):
    METRIC = Metric.DESKTOP_FEATURE_USE
    area: FeatureArea


class FrictionKind(enum.StrEnum):
    BACKEND_DISCONNECT = "backend_disconnect"
    ERROR_TOAST = "error_toast"
    LIMIT_CARD_SHOWN = "limit_card_shown"
    NOTICE_DISMISSED = "notice_dismissed"
    RENDERER_CRASH = "renderer_crash"
    SLOW_FRAME = "slow_frame"


class FrictionDetail(enum.StrEnum):
    OTHER = "other"
    # backend_disconnect
    BACKEND_EXIT = "backend_exit"
    NETWORK = "network"
    TIMEOUT = "timeout"
    # renderer_crash (Electron's render-process-gone reasons)
    CRASH = "crash"
    KILLED = "killed"
    OOM = "oom"
    # limit_card_shown
    FREE_PLAN_LIMIT = "free_plan_limit"
    # slow_frame
    MS100_TO_250MS = "100ms_to_250ms"
    MS250_TO_1S = "250ms_to_1s"
    S1_TO_5S = "1s_to_5s"
    GTE_5S = "gte_5s"
    # error_toast
    API_KEY_MISSING = "api_key_missing"
    API_KEY_REJECTED = "api_key_rejected"
    DISK_FULL = "disk_full"
    GATEWAY_AUTH_FAILED = "gateway_auth_failed"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    MICROPHONE_PERMISSION = "microphone_permission"
    POOL_SLOT_TIMEOUT = "pool_slot_timeout"
    RESTART_REQUIRED = "restart_required"
    RPC_OUT_OF_SYNC = "rpc_out_of_sync"
    STORAGE_FAILURE = "storage_failure"
    UNCLASSIFIED = "unclassified"
    # notice_dismissed
    ARTIFACTS_PARTIAL_LOAD = "artifacts_partial_load"
    BACKEND_SKEW = "backend_skew"
    BACKGROUND_QUEUE_STUCK = "background_queue_stuck"
    BILLING_BANNER = "billing_banner"
    BILLING_BLOCK = "billing_block"
    BUILD_DISCONTINUED = "build_discontinued"
    CLIENT_BEHIND = "client_behind"
    COMPOSER_QUEUE_STUCK = "composer_queue_stuck"
    CREDITS = "credits"
    FREE_TIER_NOTICE = "free_tier_notice"
    GATEWAY_ERROR = "gateway_error"
    GUI_SKEW = "gui_skew"
    INSTALL_METHOD = "install_method"
    MCP_HEALTH = "mcp_health"
    MODEL_WARNING = "model_warning"
    ONBOARDING_HANDOFF = "onboarding_handoff"
    RESTORED_DRAFT = "restored_draft"
    RUNTIME_NOT_READY = "runtime_not_ready"
    SESSION_COMPRESS = "session_compress"
    TERMINAL_BACKEND = "terminal_backend"
    TIP = "tip"
    UPDATE_AVAILABLE = "update_available"
    VOICE_LIVE_UNAVAILABLE = "voice_live_unavailable"
    VOICE_STOP_HINT = "voice_stop_hint"


_D = FrictionDetail
FRICTION_DETAILS: Final[Mapping[FrictionKind, frozenset[FrictionDetail]]] = {
    FrictionKind.BACKEND_DISCONNECT: frozenset({_D.BACKEND_EXIT, _D.NETWORK, _D.TIMEOUT, _D.OTHER}),
    FrictionKind.ERROR_TOAST: frozenset({
        _D.API_KEY_MISSING, _D.API_KEY_REJECTED, _D.DISK_FULL, _D.GATEWAY_AUTH_FAILED, _D.METHOD_NOT_ALLOWED,
        _D.MICROPHONE_PERMISSION, _D.OTHER, _D.POOL_SLOT_TIMEOUT, _D.RESTART_REQUIRED, _D.RPC_OUT_OF_SYNC,
        _D.STORAGE_FAILURE, _D.TIMEOUT, _D.UNCLASSIFIED}),
    FrictionKind.LIMIT_CARD_SHOWN: frozenset({_D.FREE_PLAN_LIMIT, _D.OTHER}),
    FrictionKind.NOTICE_DISMISSED: frozenset({
        _D.ARTIFACTS_PARTIAL_LOAD, _D.BACKEND_SKEW, _D.BACKGROUND_QUEUE_STUCK, _D.BILLING_BANNER, _D.BILLING_BLOCK,
        _D.BUILD_DISCONTINUED, _D.CLIENT_BEHIND, _D.COMPOSER_QUEUE_STUCK, _D.CREDITS, _D.FREE_TIER_NOTICE,
        _D.GATEWAY_ERROR, _D.GUI_SKEW, _D.INSTALL_METHOD, _D.MCP_HEALTH, _D.MODEL_WARNING, _D.ONBOARDING_HANDOFF,
        _D.OTHER, _D.RESTORED_DRAFT, _D.RUNTIME_NOT_READY, _D.SESSION_COMPRESS, _D.TERMINAL_BACKEND, _D.TIP,
        _D.UPDATE_AVAILABLE, _D.VOICE_LIVE_UNAVAILABLE, _D.VOICE_STOP_HINT}),
    FrictionKind.RENDERER_CRASH: frozenset({_D.CRASH, _D.KILLED, _D.OOM, _D.OTHER}),
    FrictionKind.SLOW_FRAME: frozenset({_D.MS100_TO_250MS, _D.MS250_TO_1S, _D.S1_TO_5S, _D.GTE_5S}),
}


@dataclass(frozen=True, slots=True)
class DesktopFriction(Counter):
    METRIC = Metric.DESKTOP_FRICTION
    detail: FrictionDetail
    kind: FrictionKind

    @classmethod
    def of(cls, kind: FrictionKind, detail: FrictionDetail) -> DesktopFriction:
        """A detail outside its kind's set reads `other` (`slow_frame` has none: its detail is a bucket)."""
        allowed = FRICTION_DETAILS[kind]
        return cls(detail if detail in allowed else _D.OTHER if _D.OTHER in allowed else min(allowed), kind)


class OnboardingStep(enum.StrEnum):
    CHOOSE_LATER = "choose_later"
    CONSENT = "consent"
    FIRST_MESSAGE = "first_message"
    FREE_TIER_READY = "free_tier_ready"
    GUIDE = "guide"
    GUIDE_SKIP = "guide_skip"
    MODEL_PICK = "model_pick"
    PROVIDER_API_KEY = "provider_api_key"
    PROVIDER_LOCAL = "provider_local"
    PROVIDER_OAUTH = "provider_oauth"
    PROVIDER_SETUP = "provider_setup"
    SIGN_IN = "sign_in"


class OnboardingEvent(enum.StrEnum):
    ABANDONED = "abandoned"
    COMPLETED = "completed"
    REACHED = "reached"


@dataclass(frozen=True, slots=True)
class DesktopOnboarding(Counter):
    METRIC = Metric.DESKTOP_ONBOARDING
    event: OnboardingEvent
    step: OnboardingStep


class DesktopMode(enum.StrEnum):
    BOTS = "bots"
    SESSIONS = "sessions"


@dataclass(frozen=True, slots=True)
class DesktopModeUse(Counter):
    METRIC = Metric.DESKTOP_MODE_USE
    active_minutes_bucket: ActiveMinutes
    bot_count_bucket: Size
    messages_sent_bucket: Size
    mode: DesktopMode


class FrameBucket(enum.StrEnum):
    MS50_TO_100MS = "50ms_to_100ms"
    MS100_TO_250MS = "100ms_to_250ms"
    MS250_TO_1S = "250ms_to_1s"
    S1_TO_5S = "1s_to_5s"
    GTE_5S = "gte_5s"
    NONE = "none"           # a visible day without one long frame


@dataclass(frozen=True, slots=True)
class DesktopLongFrames(Counter):
    METRIC = Metric.DESKTOP_LONG_FRAMES
    frame_bucket: FrameBucket
    visible_minutes_bucket: ActiveMinutes


class ConnectionKind(enum.StrEnum):
    CLOUD = "cloud"
    LOCAL = "local"
    REMOTE = "remote"
    SSH = "ssh"


class PrimaryKind(enum.StrEnum):
    CLOUD = "cloud"
    LOCAL = "local"
    REMOTE = "remote"
    SSH = "ssh"
    UNKNOWN = "unknown"


class LaunchMode(enum.StrEnum):
    LAST_USED = "last_used"
    PRIMARY = "primary"
    UNKNOWN = "unknown"


class RemoteAuth(enum.StrEnum):
    MIXED = "mixed"
    NONE = "none"
    OAUTH = "oauth"
    TOKEN = "token"


class CloudSource(enum.StrEnum):
    MANUAL = "manual"
    MIXED = "mixed"
    NONE = "none"
    SYNCED = "synced"


class YesNo(enum.StrEnum):
    NO = "no"
    YES = "yes"


def mix[E: enum.StrEnum](first: int, second: int, kind: type[E], names: tuple[str, str]) -> E:
    """`mixed` when both are present, else the one present, else `none`."""
    if first and second:
        return kind("mixed")
    return kind(names[0] if first else names[1] if second else "none")


@dataclass(frozen=True, slots=True)
class DesktopConnections(Counter):
    METRIC = Metric.DESKTOP_CONNECTIONS
    access_headers: YesNo
    cloud_source: CloudSource
    distinct_backends_bucket: Size
    launch_mode: LaunchMode
    primary_kind: PrimaryKind
    remote_auth: RemoteAuth
    saved_cloud_bucket: Size
    saved_remote_bucket: Size
    saved_ssh_bucket: Size
    saved_total_bucket: Size
    used_cloud: YesNo
    used_count_bucket: Size
    used_local: YesNo
    used_remote: YesNo
    used_ssh: YesNo


class ConnectTrigger(enum.StrEnum):
    LAUNCH = "launch"
    SWITCH = "switch"


class ConnectOutcome(enum.StrEnum):
    FAILED_ACTIVATE = "failed_activate"
    FAILED_DIAL = "failed_dial"
    FAILED_SIGN_IN = "failed_sign_in"
    OK = "ok"
    TIMED_OUT = "timed_out"


@dataclass(frozen=True, slots=True)
class DesktopConnectionSwitch(Counter):
    METRIC = Metric.DESKTOP_CONNECTION_SWITCH
    count_bucket: Size
    kind: ConnectionKind
    outcome: ConnectOutcome
    trigger: ConnectTrigger


__all__ = [
    "FRICTION_DETAILS", "CloudSource", "ConnectOutcome", "ConnectTrigger", "ConnectionKind", "DesktopConnectionSwitch",
    "DesktopConnections", "DesktopFeatureUse", "DesktopFriction", "DesktopLongFrames", "DesktopMode",
    "DesktopModeUse", "DesktopOnboarding", "FeatureArea", "FrameBucket", "FrictionDetail", "FrictionKind",
    "LaunchMode", "OnboardingEvent", "OnboardingStep", "PrimaryKind", "RemoteAuth", "YesNo", "mix",
]
