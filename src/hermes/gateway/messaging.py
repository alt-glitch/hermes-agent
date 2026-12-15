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

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.fs import LockTimeout
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.scalars import parse_bool
from hermes.gateway import platform_cards, platform_fields
from hermes.gateway.config import plugin_disabled
from hermes.gateway.pairing import LockedOut, PairingStore
from hermes.gateway.relay_links import RelayLinks, require_current
from hermes.gateway.telegram_setup import TelegramSetup
from hermes.rpc import messaging as msg
from hermes.rpc.cron_types import CronTarget
from hermes.rpc.server import Fail

if TYPE_CHECKING:
    from pathlib import Path

    from hermes.core.config.env import EnvFile
    from hermes.core.config.yaml import Document
    from hermes.gateway.adapter import PlatformSpec


class Messaging:
    def __init__(self, path: Path, specs: tuple[PlatformSpec, ...], startup: Mapping[str, str],
                 user: Mapping[str, object], *, launch: bool = True,
                 inherited: Mapping[str, str] | None = None, owner: ProfileOwner | None = None) -> None:
        self._owner = owner or ProfileOwner.bind(path)
        self.store = ConfigStore(path)
        self._inherited = dict(os.environ if inherited is None else inherited)
        self.relay = RelayLinks(path, startup, user, launch=launch, owner=self._owner)
        self._telegram = TelegramSetup(startup.get("TELEGRAM_ONBOARDING_URL"))
        self.pairing = PairingStore(path)
        self.specs = {s.name: s for s in specs if re.fullmatch(r"[a-zA-Z0-9_-]+", s.name)}
        self.startup = startup
        self.user = user
        self._key = secrets.token_bytes(32)

    def _spec(self, platform: str) -> PlatformSpec:
        require_current(self._owner)
        if platform not in self.specs:
            raise Fail("not_found", "This platform is no longer available.")
        return self.specs[platform]

    def _fields(self, spec: PlatformSpec, raw: Mapping[str, str],
                values: Mapping[str, str]) -> tuple[msg.ChannelField, ...]:
        """main's settings for the platform, in main's order and words, where main's page lists any (a
        platform it lists without settings, or one it does not know, keeps the adapter's own); main's
        required flag decides the page's sections."""
        card = platform_cards.cards().get(spec.name)
        if card is None or not card.fields:
            return tuple(msg.ChannelField(*platform_fields.field(spec, key, values, raw))
                         for key in platform_fields.keys(spec))
        result = []
        for item in card.fields:
            if not platform_fields.editable(item.key):
                continue
            name, kind, _required, source, value = platform_fields.field(spec, item.key, values, raw)
            result.append(msg.ChannelField(name, kind, item.required, source, value, label=item.prompt,
                                           help=item.description, url=item.url or None, advanced=item.advanced))
        return tuple(result)

    def _channel(self, spec: PlatformSpec, user: Mapping[str, object], raw: Mapping[str, str],
                 values: Mapping[str, str]) -> msg.MessagingChannel:
        fields = self._fields(spec, raw, values)
        card = platform_cards.cards().get(spec.name)
        enabled = platform_fields.enabled(spec, user, values)
        active = platform_fields.enabled(spec, self.user, self.startup)
        configured = enabled or any(field.source != "missing" for field in fields)
        ready = (all(field.source != "missing" for field in fields if field.required)
                 and (not spec.env or any(values.get(name) for name in spec.env)
                      or (spec.switched_on is not None and spec.switched_on())))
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
        if self.relay.direct_blocked(spec.name):
            enabled = ready = restart = False
            configured = configured or spec.name in self.relay.platforms
            blocked = self.relay.notice(spec.name)
        mode = None
        if spec.name in self.relay.platforms:
            mode = "exclusive" if self.relay.exclusive else "shared"
        return msg.MessagingChannel(spec.name, card.name if card else spec.label, enabled, configured, ready,
                                    blocked, restart, revision, fields, mode,
                                    description=card.description if card else "",
                                    docs_url=card.docs_url if card else "")

    def _values(self, env: EnvFile) -> dict[str, str]:
        """Resolve edits over the original process environment, excluding stale profile overrides."""
        return {**self._inherited, **env.resolve(self._inherited)}

    def channels(self) -> msg.MessagingChannels:
        require_current(self._owner)
        try:
            user, env = self.store.user(), self.store.env()
            raw, values = env.raw, self._values(env)
            rows = [self._channel(spec, user, raw, values) for spec in self.specs.values()]
        except Unreadable:
            raise Fail("internal", "The profile settings cannot be read.") from None
        # main's order; a platform main's page does not list (the in-process loopback) only once set up.
        order = {name: index for index, name in enumerate(platform_cards.cards())}
        listed = [row for row in rows if row.platform in order or row.configured]
        return msg.MessagingChannels(tuple(sorted(listed, key=lambda row: order.get(row.platform, len(order)))))

    def platform_homes(self) -> dict[str, str | None]:
        require_current(self._owner)
        try:
            tree = self.store.user()
            values = self._values(self.store.env())
        except Unreadable:
            raise Fail("internal", "The profile settings cannot be read.") from None
        direct = (spec for spec in self.specs.values() if not self.relay.direct_blocked(spec.name))
        return platform_fields.platform_homes(direct, tree, values)

    def cron_targets(self) -> tuple[CronTarget, ...]:
        return tuple(CronTarget(id=key, name=self.specs[key].label, home_target_set=home is not None)
                     for key, home in self.platform_homes().items())

    def update(self, params: msg.UpdateChannel) -> msg.MessagingChannel:
        spec = self._spec(params.platform)
        if self.relay.direct_blocked(spec.name):
            raise Fail("conflict", self.relay.direct_notice)
        if (params.enabled is None) != bool(params.edits):
            raise Fail("invalid_params", "Change the switch or save fields in separate requests.")

        def read(user: Mapping[str, object], env: EnvFile) -> msg.MessagingChannel:
            return self._channel(spec, user, env.raw, self._values(env))

        def check(user: Mapping[str, object], env: EnvFile) -> msg.MessagingChannel:
            require_current(self._owner)
            current = read(user, env)
            if current.revision != params.revision:
                raise Fail("conflict", "This platform changed. Reload it before saving.")
            return current

        def toggle(doc: Document) -> None:
            current = check(doc.data, self.store.env())
            if params.enabled and current.blocked:
                raise Fail("conflict", current.blocked)
            doc.set((spec.name, "enabled"), params.enabled)
            require_current(self._owner)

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
                    try:
                        platform_fields.validate(edit.name, edit.value.strip())
                    except ValueError as error:
                        raise Fail("invalid_params", str(error)) from error
                    env.set(edit.name, edit.value.strip())
            require_current(self._owner)

        try:
            if params.enabled is not None:
                self.store.update(toggle)
            else:
                self.store.update_env(save)
            require_current(self._owner)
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
        invitation = self._telegram.start(revision)
        if reason := self._owner.problem():
            self._telegram.cancel(invitation.pairing)
            raise Fail("conflict", reason)
        return invitation

    def telegram_poll(self, pairing: str) -> msg.TelegramStatus:
        require_current(self._owner)
        result = self._telegram.poll(pairing)
        require_current(self._owner)
        return result

    def telegram_cancel(self, pairing: str) -> None:
        self._telegram.cancel(pairing)

    def telegram_apply(self, params: msg.TelegramApply) -> msg.MessagingChannel:
        return self._telegram.apply(params, self.update)

    def pairings(self) -> msg.Pairings:
        require_current(self._owner)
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
