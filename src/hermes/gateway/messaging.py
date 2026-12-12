"""One running profile's messaging settings and pairing requests.

Use the exact platform inventory and startup configuration used by this gateway. Compare a
fresh read with that snapshot to show when a restart is needed, even after navigating away,
another editor's change, or a restart from the terminal. A switch writes config.yaml. A set
of field edits writes only .env, under one lock. Neither operation receives saved credentials
from a renderer.
"""

import hashlib
import os
import re
import secrets
from collections.abc import Mapping
from typing import TYPE_CHECKING

from hermes.core.config.env import NAME, UNWRITABLE, write_denied
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.fs import LockTimeout
from hermes.core.scalars import parse_bool
from hermes.gateway.config import is_credential, platform_settings, plugin_disabled
from hermes.gateway.pairing import LockedOut, PairingStore
from hermes.gateway.telegram_setup import TelegramSetup
from hermes.rpc import messaging as msg
from hermes.rpc.cron_types import CronTarget
from hermes.rpc.server import Fail

if TYPE_CHECKING:
    from pathlib import Path

    from hermes.core.config.env import EnvFile
    from hermes.core.config.yaml import Document
    from hermes.gateway.adapter import PlatformSpec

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


def _keys(spec: PlatformSpec) -> tuple[str, ...]:
    prefix = spec.env_prefix
    access = () if spec.trusted else (f"{prefix}_ALLOWED_USERS", spec.home_env or f"{prefix}_HOME_CHANNEL")
    keys = (*spec.env, *spec.requires, *_REQUIRED.get(spec.name, ()), *_OPTIONS.get(spec.name, ()), *access)
    return tuple(dict.fromkeys(key for key in keys if not write_denied(key) and NAME.fullmatch(key)
                               and (not spec.factory.startswith("plugin:") or key.startswith(f"{prefix}_"))))


def _field(spec: PlatformSpec, key: str, values: Mapping[str, str], raw: Mapping[str, str]) -> msg.ChannelField:
    source = "profile" if raw.get(key) else "environment" if values.get(key) else "missing"
    listed = key.endswith(("_ALLOWED_USERS", "_ALLOWED_CHANNELS", "_ALLOWED_ROLES", "_ALLOWED_GROUPS",
                           "_ALLOWED_ROOMS", "_GROUP_ALLOWED", "_IGNORED_CHANNELS"))
    private = (is_credential(key) or key.endswith(("_PROXY", "_AUTH_TAG", "_CLIENT_STATE", "_JSON"))
               or (key.endswith("_URL") and any(c in raw.get(key, "") for c in "@?#"))
               or (spec.factory.startswith("plugin:") and key in spec.env))
    required = spec.requires or _REQUIRED.get(spec.name, ()) or (spec.env if len(spec.env) == 1 else ())
    # The literal assignment, never an expansion that could reveal another secret via ${NAME}.
    return msg.ChannelField(key, "secret" if private else "list" if listed else "text", key in required,
                            source, None if private else raw.get(key))


def _validate(key: str, text: str) -> None:
    if not text or UNWRITABLE.search(text):
        raise Fail("invalid_params", f"Enter a single value for {key}.")
    if key == "TELEGRAM_BOT_TOKEN" and not re.fullmatch(r"\d+:[a-zA-Z0-9_-]{30,}", text):
        raise Fail("invalid_params", "Enter the complete Telegram bot token from @BotFather.")
    if key == "SLACK_BOT_TOKEN" and not text.startswith("xoxb-"):
        raise Fail("invalid_params", "Slack bot tokens start with xoxb-.")
    if key == "SLACK_APP_TOKEN" and not text.startswith("xapp-"):
        raise Fail("invalid_params", "Slack app tokens start with xapp-.")
    for item in (piece.strip() for piece in text.split(",") if piece.strip()):
        if key == "TELEGRAM_ALLOWED_USERS" and not item.isdecimal():
            raise Fail("invalid_params", "Telegram users need numeric user IDs.")
        if key == "SLACK_ALLOWED_USERS" and not re.fullmatch(r"[UW][A-Z0-9]{2,}|\*", item):
            raise Fail("invalid_params", "Enter Slack member IDs like U01ABC2DEF3.")


def _enabled(spec: PlatformSpec, user: Mapping[str, object], values: Mapping[str, str]) -> bool:
    return platform_settings(user, user, values, spec.name, spec.env, spec.env_prefix,
                             requires=spec.requires) is not None


class Messaging:
    def __init__(self, path: Path, specs: tuple[PlatformSpec, ...], startup: Mapping[str, str],
                 user: Mapping[str, object]) -> None:
        self.store = ConfigStore(path)
        self._telegram = TelegramSetup(startup.get("TELEGRAM_ONBOARDING_URL"))
        self.pairing = PairingStore(path)
        self.specs = {s.name: s for s in specs if re.fullmatch(r"[a-zA-Z0-9_-]+", s.name)}
        self.startup = startup
        self.user = user
        self._key = secrets.token_bytes(32)

    def _spec(self, platform: str) -> PlatformSpec:
        if platform not in self.specs:
            raise Fail("not_found", "This platform is no longer available.")
        return self.specs[platform]

    def _channel(self, spec: PlatformSpec, user: Mapping[str, object], raw: Mapping[str, str],
                 values: Mapping[str, str]) -> msg.MessagingChannel:
        fields = tuple(_field(spec, key, values, raw) for key in _keys(spec))
        enabled = _enabled(spec, user, values)
        active = _enabled(spec, self.user, self.startup)
        configured = enabled or any(field.source != "missing" for field in fields)
        ready = (all(field.source != "missing" for field in fields if field.required)
                 and (not spec.env or any(values.get(name) for name in spec.env)))
        blocked = plugin_disabled(user, spec.name)
        if blocked:
            blocked = f"Enable {blocked} in Plugins before connecting."
        if not parse_bool(values.get(f"{spec.env_prefix}_ENABLED"), default=True):
            blocked = f"{spec.env_prefix}_ENABLED is off in the environment."
        changed = any(self.startup.get(f.name) != values.get(f.name) for f in fields)
        restart = (active and (not enabled or changed)) or (not active and enabled and ready)
        # Never hand clients an unkeyed digest of low-entropy credentials.
        signature = (enabled, blocked, [(f.name, raw.get(f.name), values.get(f.name)) for f in fields])
        revision = hashlib.blake2b(repr(signature).encode(), key=self._key, digest_size=16).hexdigest()
        return msg.MessagingChannel(spec.name, spec.label, enabled, configured, ready, blocked,
                                    restart, revision, fields)

    def channels(self) -> msg.MessagingChannels:
        try:
            user, env = self.store.user(), self.store.env()
            raw, values = env.raw, {**os.environ, **env.resolve(os.environ)}
            return msg.MessagingChannels(tuple(self._channel(spec, user, raw, values) for spec in self.specs.values()))
        except Unreadable:
            raise Fail("internal", "The profile settings cannot be read.") from None

    def cron_targets(self) -> tuple[CronTarget, ...]:
        """Use the adapter's own activation and home-channel rules. Never return an address."""
        try:
            tree = self.store.user()
            values = {**os.environ, **self.store.env().resolve(os.environ)}
        except Unreadable:
            raise Fail("internal", "The profile settings cannot be read.") from None
        targets = []
        for spec in self.specs.values():
            if spec.trusted or plugin_disabled(tree, spec.name):
                continue
            active = platform_settings(tree, tree, values, spec.name, spec.env, spec.env_prefix,
                                       home_env=spec.home_env, home_default=spec.home_default,
                                       requires=spec.requires)
            if active is not None:
                targets.append(CronTarget(id=spec.name, name=spec.label,
                                          home_target_set=active.home_channel is not None))
        return tuple(targets)

    def update(self, params: msg.UpdateChannel) -> msg.MessagingChannel:
        spec = self._spec(params.platform)
        if (params.enabled is None) != bool(params.edits):
            raise Fail("invalid_params", "Change the switch or save fields in separate requests.")

        def read(user: Mapping[str, object], env: EnvFile) -> msg.MessagingChannel:
            return self._channel(spec, user, env.raw, {**os.environ, **env.resolve(os.environ)})

        def check(user: Mapping[str, object], env: EnvFile) -> msg.MessagingChannel:
            current = read(user, env)
            if current.revision != params.revision:
                raise Fail("conflict", "This platform changed. Reload it before saving.")
            return current

        def toggle(doc: Document) -> None:
            current = check(doc.data, self.store.env())
            if params.enabled and current.blocked:
                raise Fail("conflict", current.blocked)
            doc.set((spec.name, "enabled"), params.enabled)

        def save(env: EnvFile) -> None:
            current = check(self.store.user(), env)
            allowed = {f.name: f for f in current.fields}
            for edit in params.edits:
                field = allowed.pop(edit.name, None)
                if field is None:
                    raise Fail("invalid_params", "Each change must name one editable field on this platform.")
                if edit.value is None:
                    if field.source == "environment":
                        raise Fail("conflict", "An inherited value cannot be removed from the profile.")
                    env.delete(edit.name)
                else:
                    _validate(edit.name, edit.value.strip())
                    env.set(edit.name, edit.value.strip())

        try:
            if params.enabled is not None:
                self.store.update(toggle)
            else:
                self.store.update_env(save)
            return read(self.store.user(), self.store.env())
        except LockTimeout:
            raise Fail("busy", "The profile is being edited. Try again.") from None
        except (Unreadable, ValueError, OSError):
            raise Fail("internal", "The profile settings could not be saved.") from None

    def telegram_start(self, revision: str) -> msg.TelegramInvitation:
        self._spec("telegram")
        channel = next(row for row in self.channels().channels if row.platform == "telegram")
        if channel.revision != revision or channel.blocked:
            raise Fail("conflict", channel.blocked or "Telegram settings changed. Reload before starting.")
        return self._telegram.start(revision)

    def telegram_poll(self, pairing: str) -> msg.TelegramStatus:
        return self._telegram.poll(pairing)

    def telegram_cancel(self, pairing: str) -> None:
        self._telegram.cancel(pairing)

    def telegram_apply(self, params: msg.TelegramApply) -> msg.MessagingChannel:
        return self._telegram.apply(params, self.update)

    def pairings(self) -> msg.Pairings:
        users = []
        for name in self.pairing.platforms():
            if name in self.specs:
                users.extend(msg.PairingUser(name, p.user_id, p.user_name, p.created_at, p.request)
                             for p in self.pairing.pending(name))
                users.extend(msg.PairingUser(name, a.user_id, a.user_name, a.approved_at, None)
                             for a in self.pairing.approved(name))
        return msg.Pairings(tuple(users))

    def approve(self, params: msg.ApprovePairing) -> None:
        name = self._spec(params.platform).name
        try:
            if (params.request_id not in {p.request for p in self.pairing.pending(name)}
                    or self.pairing.approve(name, params.request_id) is None):
                raise Fail("not_found", "That pairing request has expired or was already approved.")
        except LockedOut:
            raise Fail("busy", "Pairing is temporarily locked. Try again later.") from None

    def revoke(self, params: msg.RevokePairing) -> None:
        if not self.pairing.revoke(self._spec(params.platform).name, params.user):
            raise Fail("not_found", "This user is no longer paired.")
