"""Editable platform settings, credential classification and validation for both gateway setup surfaces."""

import re
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Literal, NamedTuple

from hermes.core.config.env import NAME, UNWRITABLE, write_denied
from hermes.core.scalars import parse_bool
from hermes.gateway.config import _explicit, is_credential, platform_settings, plugin_disabled

if TYPE_CHECKING:
    from hermes.gateway.adapter import PlatformSpec


class Field(NamedTuple):
    name: str
    kind: Literal["secret", "list", "text"]
    required: bool
    source: Literal["profile", "environment", "missing"]
    value: str | None


# Adapter-specific settings beyond the variables that switch the adapter on. Never use all
# environment variables matching a prefix: some are executable paths or server policy.
_REQUIRED = {
    "slack": ("SLACK_BOT_TOKEN", "SLACK_APP_TOKEN"),
    "sms": ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER"),
    "mattermost": ("MATTERMOST_URL", "MATTERMOST_TOKEN"),
    "teams": ("TEAMS_CLIENT_ID", "TEAMS_CLIENT_SECRET"),
    "line": ("LINE_CHANNEL_ACCESS_TOKEN", "LINE_CHANNEL_SECRET"),
    "photon": ("PHOTON_PROJECT_ID", "PHOTON_PROJECT_SECRET"),
}
_OPTIONS = {
    "telegram": ("TELEGRAM_PROXY",),
    "discord": ("DISCORD_ALLOWED_CHANNELS", "DISCORD_ALLOWED_ROLES", "DISCORD_REPLY_TO_MODE"),
    "slack": ("SLACK_ALLOWED_CHANNELS", "SLACK_IGNORED_CHANNELS"),
    "matrix": ("MATRIX_HOMESERVER", "MATRIX_USER_ID", "MATRIX_DEVICE_ID", "MATRIX_RECOVERY_KEY"),
    "signal": ("SIGNAL_GROUP_ALLOWED_USERS",),
    "simplex": ("SIMPLEX_GROUP_ALLOWED",),
    "email": ("EMAIL_IMAP_PORT", "EMAIL_SMTP_PORT"),
    "irc": ("IRC_CHANNEL", "IRC_NICKNAME", "IRC_SERVER_PASSWORD", "IRC_NICKSERV_PASSWORD", "IRC_PORT"),
    "whatsapp": ("WHATSAPP_MODE", "WHATSAPP_DM_POLICY"),
    "whatsapp_cloud": ("WHATSAPP_CLOUD_APP_SECRET", "WHATSAPP_CLOUD_VERIFY_TOKEN"),
    "buzz": ("BUZZ_PRIVATE_KEY", "BUZZ_AUTH_TAG", "BUZZ_CHANNELS"),
    "ntfy": ("NTFY_SERVER_URL", "NTFY_TOKEN", "NTFY_PUBLISH_TOPIC"),
    "teams": ("TEAMS_TENANT_ID", "TEAMS_HOST", "TEAMS_PORT"),
    "line": ("LINE_ALLOWED_GROUPS", "LINE_ALLOWED_ROOMS", "LINE_PUBLIC_URL"),
    "google_chat": ("GOOGLE_CHAT_PROJECT_ID", "GOOGLE_CHAT_SERVICE_ACCOUNT_JSON"),
    "sms": ("SMS_WEBHOOK_URL", "SMS_WEBHOOK_PORT"),
    "raft": ("RAFT_CHANNEL_TOKEN",),
    "webhook": ("WEBHOOK_SECRET", "WEBHOOK_PORT"),
}


def keys(spec: PlatformSpec) -> tuple[str, ...]:
    prefix = spec.env_prefix
    access = () if spec.trusted else (f"{prefix}_ALLOWED_USERS", spec.home_env or f"{prefix}_HOME_CHANNEL")
    keys = (*spec.env, *spec.requires, *spec.setup_env, *_REQUIRED.get(spec.name, ()),
            *_OPTIONS.get(spec.name, ()), *access)
    return tuple(dict.fromkeys(key for key in keys if not write_denied(key) and NAME.fullmatch(key)
                               and (not spec.factory.startswith("plugin:") or key.startswith(f"{prefix}_")
                                    or key in spec.setup_env)))


def editable(key: str) -> bool:
    """A setting a setup surface may write into the profile's `.env`."""
    return not write_denied(key) and NAME.fullmatch(key) is not None


def field(spec: PlatformSpec, key: str, values: Mapping[str, str], raw: Mapping[str, str]) -> Field:
    source: Literal["profile", "environment", "missing"] = (
        "profile" if raw.get(key) else "environment" if values.get(key) else "missing")
    listed = key.endswith(("_ALLOWED_USERS", "_ALLOWED_CHANNELS", "_ALLOWED_ROLES", "_ALLOWED_GROUPS",
                           "_ALLOWED_ROOMS", "_GROUP_ALLOWED", "_IGNORED_CHANNELS"))
    private = (is_credential(key) or key.endswith(("_PROXY", "_AUTH_TAG", "_CLIENT_STATE", "_JSON"))
               or (key.endswith("_URL") and any(c in raw.get(key, "") for c in "@?#"))
               or (spec.factory.startswith("plugin:") and key in spec.env))
    required = spec.requires or _REQUIRED.get(spec.name, ()) or (spec.env if len(spec.env) == 1 else ())
    # The literal assignment, never an expansion that could reveal another secret via ${NAME}.
    return Field(key, "secret" if private else "list" if listed else "text", key in required,
                 source, None if private else raw.get(key))


def validate(key: str, text: str) -> None:
    if not text or UNWRITABLE.search(text):
        raise ValueError(f"Enter a single value for {key}.")
    if key == "TELEGRAM_BOT_TOKEN" and not re.fullmatch(r"\d+:[a-zA-Z0-9_-]{30,}", text):
        raise ValueError("Enter the complete Telegram bot token from @BotFather.")
    if key == "SLACK_BOT_TOKEN" and not text.startswith("xoxb-"):
        raise ValueError("Slack bot tokens start with xoxb-.")
    if key == "SLACK_APP_TOKEN" and not text.startswith("xapp-"):
        raise ValueError("Slack app tokens start with xapp-.")
    for item in (piece.strip() for piece in text.split(",") if piece.strip()):
        if key == "TELEGRAM_ALLOWED_USERS" and not item.isdecimal():
            raise ValueError("Telegram users need numeric user IDs.")
        if key == "SLACK_ALLOWED_USERS" and not re.fullmatch(r"[UW][A-Z0-9]{2,}|\*", item):
            raise ValueError("Enter Slack member IDs like U01ABC2DEF3.")


def enabled(spec: PlatformSpec, user: Mapping[str, object], values: Mapping[str, str]) -> bool:
    return platform_settings(user, user, values, spec.name, spec.env, spec.env_prefix,
                             requires=spec.requires, switched_on=spec.switched_on) is not None


def platform_homes(specs: Iterable[PlatformSpec], user: Mapping[str, object],
                   values: Mapping[str, str]) -> dict[str, str | None]:
    """Enabled messaging platforms and optional home labels. Keep addresses and secrets here."""
    homes: dict[str, str | None] = {}
    for spec in specs:
        if spec.trusted or plugin_disabled(user, spec.name):
            continue
        active = platform_settings(user, user, values, spec.name, spec.env, spec.env_prefix,
                                   home_env=spec.home_env, home_default=spec.home_default, requires=spec.requires,
                                   switched_on=spec.switched_on, home=spec.home)
        if active is not None:
            home = active.home_channel
            homes[spec.name] = (home.name or "Home") if home else None
    return homes


RELAY_NOTICE = ("Team Gateway disables direct messaging on this instance. "
                "This gateway can manage shared bot accounts but cannot relay messages yet.")


def exclusive_relay(values: Mapping[str, str], user: Mapping[str, object]) -> bool:
    """Only an explicitly provisioned instance can turn off direct platform setup."""
    return bool(values.get("GATEWAY_RELAY_URL", "").strip() and _explicit(user, "relay") is not False
                and not parse_bool(values.get("GATEWAY_RELAY_ALLOW_DIRECT_PLATFORMS")))
