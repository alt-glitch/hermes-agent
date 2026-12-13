"""Shared metrics on the wire: the profile's answer, and the facts the Desktop and the terminal UI
report about themselves. Every value is one of the contract's closed sets (`hermes.telemetry`), so a
client can only send what `main` collects; the server records nothing unless collection is on."""

from dataclasses import dataclass
from typing import Literal

from hermes.telemetry.contract import ApplyMode, UpdateOutcome
from hermes.telemetry.desktop import (
    ConnectionKind,
    ConnectOutcome,
    ConnectTrigger,
    DesktopMode,
    FeatureArea,
    FrameBucket,
    FrictionDetail,
    FrictionKind,
    LaunchMode,
    OnboardingEvent,
    OnboardingStep,
    PrimaryKind,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class SharedMetricsConsent:
    """The profile's answer as its `config.yaml` holds it. `decided` false: offer the question;
    `reask`: an off answer an older build may have saved unseen, asked once more with the reason."""

    enabled: bool
    send: bool
    decided: bool
    reask: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class SetSharedMetrics:
    """Both opt-ins at once (sending is forced off without collection). `first_run`: the Desktop's
    first-run answer, which also counts the finished setup."""

    enabled: bool
    send: bool = False
    first_run: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class SlashCommandUsed:
    """A slash command the person typed, handled locally or not. `command` is the typed name (no
    arguments); the server keeps it only when it names a registry command. `origin` says what a
    non-registry name was, so a skill's or a plugin's own name never leaves the machine."""

    command: str
    origin: Literal["command", "skill", "plugin"] = "command"


@dataclass(frozen=True, slots=True, kw_only=True)
class StartupMeasured:
    """The client's own launch-to-ready time, once per launch (`launch_id` latches a reconnect)."""

    surface: Literal["desktop", "tui"]
    elapsed_ms: int
    launch_id: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class UpdateRunReported:
    """One packaged Desktop self-update, sent after the restart that applied it."""

    outcome: UpdateOutcome
    failed_stage: Literal["apply", "download", "restart", "verify", "other"] | None = None
    duration_ms: int = 0
    mode: ApplyMode = ApplyMode.UNKNOWN
    from_commit_date: float | None = None
    """Seconds since the epoch of the commit the update started from (the install stamp's `commitDate`)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class FeatureUsed:
    area: FeatureArea


@dataclass(frozen=True, slots=True, kw_only=True)
class FrictionSeen:
    """One friction event: `friction` is the kind, `detail` one of that kind's details."""

    friction: FrictionKind
    detail: FrictionDetail


@dataclass(frozen=True, slots=True, kw_only=True)
class OnboardingStepped:
    step: OnboardingStep
    event: OnboardingEvent


@dataclass(frozen=True, slots=True, kw_only=True)
class ModeDay:
    mode: DesktopMode
    active_ms: int = 0
    messages_sent: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class DesktopDay:
    """One finished UTC day (`YYYY-MM-DD`) of Bot Mode and Sessions use."""

    day: str
    modes: tuple[ModeDay, ...] = ()
    bot_count: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class FrameCount:
    bucket: FrameBucket
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class LongFramesDay:
    """One finished UTC day's long animation frames, with the time the window was visible."""

    day: str
    frames: tuple[FrameCount, ...] = ()
    visible_ms: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectionInventory:
    """Saved machine connections by kind, as counts (the local one always exists)."""

    saved_cloud: int = 0
    saved_remote: int = 0
    saved_ssh: int = 0
    distinct_backends: int = 0
    primary_kind: PrimaryKind = PrimaryKind.UNKNOWN
    launch_mode: LaunchMode = LaunchMode.UNKNOWN
    token_auth: int = 0
    oauth_auth: int = 0
    cloud_synced: int = 0
    cloud_manual: int = 0
    access_headers: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectCount:
    kind: ConnectionKind
    trigger: ConnectTrigger
    outcome: ConnectOutcome
    count: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectionsDay:
    """One finished UTC day of machine connections: the inventory, the kinds used, the connects."""

    day: str
    inventory: ConnectionInventory = ConnectionInventory()
    used_kinds: tuple[ConnectionKind, ...] = ()
    used_count: int = 0
    switches: tuple[ConnectCount, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class DayRecorded:
    """True once the day is settled (recorded, already reported, or out of range): drop it. False
    keeps it for the next attach (collection is off, or the store was busy)."""

    recorded: bool
