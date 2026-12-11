"""The adapter contract: what a platform adapter implements, and how the gateway builds one.

An adapter only translates. It turns platform events into `Inbound` values and hands each to the
sink, turns one `Outbound` into one platform write and reports its fate as a `SendResult`, and
declares what it can do as `AdapterCaps`. It holds no queue, no busy state, no dedupe cache and no
retry loop: the gateway owns chunking, retry-after, typing cadence, reconnect supervision, media
caching and the durable ledgers, once for every platform.

Rules an adapter keeps:

- `listen` awaits `sink(inbound)` before it acknowledges the event to the platform (advancing a
  poll offset, answering a webhook). The sink returns once the inbound is durably admitted, so a
  crash between the two only causes a redelivery, which the ledger drops.
- `send` makes at most one platform message and never retries by itself; a timeout after the
  request left is `Outcome.UNKNOWN`, not a guess. A 429 is `REFUSED` with `retry_after`.
- `edit` with unchanged text is a success (the platform's "not modified" is not an error), which
  is how the gateway settles an unknown edit: by repeating it.
- `connect` raises `Fatal` for what retrying cannot fix (a rejected token, a missing package) and
  any other exception for what it may (network). `listen` raising ends one connection; the
  supervisor reconnects with backoff.
- Nothing is read from the process environment or `~`: the factory gets the profile's `Home`,
  its settings and its secrets as values.

A platform is registered as a `PlatformSpec` (data). Its module is imported only when the
platform is configured, so a gateway with no platform imports no adapter.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from hermes_plugin.platform import Adapter, Command, Fatal, Sink

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

__all__ = ["Adapter", "Command", "Factory", "Fatal", "PlatformSpec", "Sink"]


type Factory = Callable[["PlatformSettings", "Home"], Adapter]


@dataclass(frozen=True, slots=True)
class PlatformSpec:
    """A platform the gateway can serve, as data.

    `factory` is `"module:function"`, imported only when the platform is configured. `env` names
    the variables whose presence configures it (`TELEGRAM_BOT_TOKEN`); `extra` is the `pm` extra
    that installs its SDK, named in the error when the import fails. `env_prefix` is the prefix of
    the generic variables (`<PREFIX>_ALLOWED_USERS`, `<PREFIX>_HOME_CHANNEL`, ...); `home_env`
    names the home-channel variable where it is not `<PREFIX>_HOME_CHANNEL` (`MATRIX_HOME_ROOM`).
    `tier` and `display` are `main`'s display tier (`high`: edits, personal use; `medium`: edits,
    customer-facing; `low`: no edits; `minimal`: batch delivery) and the display settings it
    overrides (`{"tool_progress": "off"}`), the platform's defaults under the user's config.
    """

    name: str
    label: str
    factory: str
    env_prefix: str
    env: tuple[str, ...] = ()
    extra: str | None = None
    tier: str = "high"
    display: Mapping[str, Any] = field(default_factory=dict)
    home_env: str | None = None
    allowlist_silences_pairing: bool = False
    """With an allowlist set, an unknown DM is ignored instead of answered with a pairing code."""

    def load(self) -> Factory:
        """Import the adapter module. A missing SDK becomes `Fatal` naming the extra to install."""
        import importlib

        module_name, _, attribute = self.factory.partition(":")
        try:
            module = importlib.import_module(module_name)
        except ModuleNotFoundError as error:
            if self.extra is None or (error.name or "").startswith("hermes"):
                raise
            hint = f"hermes pm install --extra {self.extra}"
            raise Fatal(f"{self.label} needs the '{self.extra}' extra: {hint}") from error
        return getattr(module, attribute)
