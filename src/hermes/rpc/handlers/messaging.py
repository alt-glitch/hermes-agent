"""Config and pairing for the connected profile, provided by the running gateway."""

from dataclasses import replace
from typing import TYPE_CHECKING, Literal, Protocol

from hermes.plugins import CatalogEntry, catalog_entry, management
from hermes.rpc import messaging as msg
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services
    from hermes.rpc.cron_types import CronTarget


class RelayAccess(Protocol):
    def accounts(self, platform: str) -> msg.RelayAccounts: ...
    def invite(self, platform: str) -> msg.RelayInvitation: ...
    def poll(self, ticket: str) -> msg.RelayProgress: ...
    def unlink(self, platform: str, user: str) -> None: ...


class MessagingHost(Protocol):
    @property
    def relay(self) -> RelayAccess: ...
    def channels(self) -> msg.MessagingChannels: ...
    def platform_homes(self) -> dict[str, str | None]: ...
    def cron_targets(self) -> tuple[CronTarget, ...]: ...
    def update(self, params: msg.UpdateChannel) -> msg.MessagingChannel: ...
    def telegram_start(self, revision: str) -> msg.TelegramInvitation: ...
    def telegram_poll(self, pairing: str) -> msg.TelegramStatus: ...
    def telegram_cancel(self, pairing: str) -> None: ...
    def telegram_apply(self, params: msg.TelegramApply) -> msg.MessagingChannel: ...
    def pairings(self) -> msg.Pairings: ...
    def approve(self, params: msg.ApprovePairing) -> None: ...
    def revoke(self, params: msg.RevokePairing) -> None: ...


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.MESSAGING_LIST)(channels)
    handlers.add(m.MESSAGING_UPDATE)(update)
    handlers.add(m.TELEGRAM_START)(telegram_start)
    handlers.add(m.TELEGRAM_POLL)(telegram_poll)
    handlers.add(m.TELEGRAM_CANCEL)(telegram_cancel)
    handlers.add(m.TELEGRAM_APPLY)(telegram_apply)
    handlers.add(m.RELAY_LIST)(relay_list)
    handlers.add(m.RELAY_INVITE)(relay_invite)
    handlers.add(m.RELAY_POLL)(relay_poll)
    handlers.add(m.RELAY_UNLINK)(relay_unlink)
    handlers.add(m.PAIRING_LIST)(pairings)
    handlers.add(m.PAIRING_APPROVE)(approve)
    handlers.add(m.PAIRING_REVOKE)(revoke)


def _host(call: Call[Services]) -> MessagingHost:
    host = call.services.messaging
    if host is None:
        raise Fail("unsupported", "Connect to a running gateway to manage messaging.")
    return host


def channels(call: Call[Services], params: m.Empty) -> msg.MessagingChannels:
    listing = _host(call).channels()
    return replace(listing, available=_available(call, listing))


_BADGES: dict[str, Literal["official", "verified"]] = {"included": "official", "official": "official",
                                                       "verified": "verified"}


def _first_sentence(text: str) -> str:
    """main's plugin_catalog_presence.first_sentence: the description up to its first ". "."""
    head, dot, _rest = " ".join(text.split()).partition(". ")
    return f"{head}." if dot else head


def _platform(row: CatalogEntry) -> msg.CatalogPlatform:
    """One row as main's list reads the catalogue: its title (else its name) and its description's first
    sentence. A port this release includes reads as the catalogue lists it, not as its manifest does."""
    listed = catalog_entry(row.name) or row
    return msg.CatalogPlatform(name=row.name, title=listed.title or listed.name,
                               summary=_first_sentence(listed.description), badge=_BADGES[row.tier])


def _available(call: Call[Services], listing: msg.MessagingChannels) -> tuple[msg.CatalogPlatform, ...]:
    """main's "Available to install" (catalog_platform_listing.available_catalog_platforms): the catalogue's
    official and verified messaging platforms that are neither installed for the profile nor one of the platforms
    listed above, each summed up in its first sentence, sorted by title. A plugin left out of this version stays
    in the list; installing it says so (the plugin host's refusal)."""
    shown = {channel.platform for channel in listing.channels}
    installed = {row.id for row in management.installed(call.services.home)}
    rows = (_platform(row)
            for row in management.offers("", "all")
            if row.category == "platform" and row.tier in _BADGES
            and row.name not in installed and row.name not in shown)
    return tuple(sorted(rows, key=lambda row: row.title.lower()))


def update(call: Call[Services], params: msg.UpdateChannel) -> msg.MessagingChannel:
    result = _host(call).update(params)
    config_files.changed(call.services, f"{params.platform}.enabled" if params.enabled is not None
                         else f"messaging.{params.platform}")
    return result


def relay_list(call: Call[Services], params: msg.RelayPlatform) -> msg.RelayAccounts:
    return _host(call).relay.accounts(params.platform)


def relay_invite(call: Call[Services], params: msg.RelayPlatform) -> msg.RelayInvitation:
    return _host(call).relay.invite(params.platform)


def relay_poll(call: Call[Services], params: msg.RelayPoll) -> msg.RelayProgress:
    return _host(call).relay.poll(params.invitation)


def relay_unlink(call: Call[Services], params: msg.RelayUnlink) -> m.Ok:
    _host(call).relay.unlink(params.platform, params.user)
    return m.Ok()


def pairings(call: Call[Services], params: m.Empty) -> msg.Pairings:
    return _host(call).pairings()


def approve(call: Call[Services], params: msg.ApprovePairing) -> m.Ok:
    _host(call).approve(params)
    return m.Ok()


def revoke(call: Call[Services], params: msg.RevokePairing) -> m.Ok:
    _host(call).revoke(params)
    return m.Ok()


def telegram_start(call: Call[Services], params: msg.TelegramStart) -> msg.TelegramInvitation:
    return _host(call).telegram_start(params.revision)


def telegram_poll(call: Call[Services], params: msg.TelegramRef) -> msg.TelegramStatus:
    return _host(call).telegram_poll(params.pairing)


def telegram_cancel(call: Call[Services], params: msg.TelegramRef) -> m.Ok:
    _host(call).telegram_cancel(params.pairing)
    return m.Ok()


def telegram_apply(call: Call[Services], params: msg.TelegramApply) -> msg.MessagingChannel:
    result = _host(call).telegram_apply(params)
    config_files.changed(call.services, "messaging.telegram", "telegram.enabled")
    return result
