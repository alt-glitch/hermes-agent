"""Profile-local messaging setup. Only non-sensitive editable values go back to a client."""

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True, slots=True)
class ChannelField:
    name: str
    kind: Literal["secret", "text", "list"]
    required: bool
    source: Literal["profile", "environment", "missing"]
    value: str | None


@dataclass(frozen=True, slots=True)
class MessagingChannel:
    platform: str
    label: str
    enabled: bool
    configured: bool
    ready: bool
    blocked: str | None
    restart_required: bool
    revision: str
    fields: tuple[ChannelField, ...]
    relay: Literal["shared", "exclusive"] | None = None


@dataclass(frozen=True, slots=True)
class MessagingChannels:
    channels: tuple[MessagingChannel, ...]


@dataclass(frozen=True, slots=True)
class ChannelEdit:
    name: str
    value: str | None = field(repr=False)
    """Null removes the profile's stored value. Omitting a field leaves it alone."""


@dataclass(frozen=True, slots=True)
class UpdateChannel:
    platform: str
    revision: str
    enabled: bool | None = None
    edits: tuple[ChannelEdit, ...] = ()


@dataclass(frozen=True, slots=True)
class PairingUser:
    platform: str
    user: str
    name: str | None
    timestamp: float
    request_id: str | None
    """Pending requests have a stable handle. The pairing code never leaves the platform."""


@dataclass(frozen=True, slots=True)
class Pairings:
    users: tuple[PairingUser, ...]


@dataclass(frozen=True, slots=True)
class ApprovePairing:
    platform: str
    request_id: str


@dataclass(frozen=True, slots=True)
class RevokePairing:
    platform: str
    user: str


@dataclass(frozen=True, slots=True)
class TelegramStart:
    revision: str


@dataclass(frozen=True, slots=True)
class TelegramInvitation:
    pairing: str
    link: str
    qr: tuple[str, ...]
    """The QR matrix, one row of dark (1) and light (0) modules per string."""
    expires_at: float
    suggested_username: str


@dataclass(frozen=True, slots=True)
class TelegramRef:
    pairing: str


@dataclass(frozen=True, slots=True)
class TelegramStatus:
    state: Literal["waiting", "ready", "expired"]
    username: str | None = None
    owner: str | None = None


@dataclass(frozen=True, slots=True)
class TelegramApply:
    pairing: str
    allowed_users: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RelayPlatform:
    platform: str


@dataclass(frozen=True, slots=True)
class RelayAccount:
    user: str
    label: str


@dataclass(frozen=True, slots=True)
class RelayAccounts:
    managed_by: Literal["connector", "portal", "unknown"]
    portal_url: str | None
    accounts: tuple[RelayAccount, ...]


@dataclass(frozen=True, slots=True)
class RelayInvitation:
    invitation: str
    command: str = field(repr=False)
    expires_at: float
    bot_url: str | None
    qr: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RelayPoll:
    invitation: str


@dataclass(frozen=True, slots=True)
class RelayProgress:
    state: Literal["pending", "refused", "expired", "inactive", "linked"]


@dataclass(frozen=True, slots=True)
class RelayUnlink:
    platform: str
    user: str
