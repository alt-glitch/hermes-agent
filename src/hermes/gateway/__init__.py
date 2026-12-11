"""Layer 4: the messaging gateway, the long-running process a user reaches their agent through.

Contract (what the `platforms` adapters code against):
- `types`: the frozen values at the adapter boundary (`ChatRef`, `Sender`, `Inbound`, `Outbound`,
  `ReplyTarget`, `SendResult`, `AdapterCaps`, `Wait`, `Identity`).
- `adapter`: the `Adapter` protocol, `PlatformSpec` (a platform as data), `Fatal`, `Command`,
  `Listener` (where an HTTP-receiving adapter is served).
- `config`: `PlatformSettings` and the parse of a profile's config and secrets.
- `keys`: `Address`, a conversation's identity, and `session_key`, the label `main` stored it under
  (the route store resolves an address to its label, `inbound.routing.Router.resolve`).
- `platforms`: the registry (`SPECS`) and the adapters themselves.
"""

from hermes.gateway.adapter import Adapter, Command, Fatal, Listener, PlatformSpec, Sink
from hermes.gateway.config import HomeChannel, PlatformSettings
from hermes.gateway.keys import Address, KeyPolicy, address, session_key
from hermes.gateway.types import (
    AdapterCaps,
    Button,
    Buttons,
    ChatRef,
    ChatType,
    Identity,
    Inbound,
    Length,
    MediaKind,
    MediaRef,
    Outbound,
    Outcome,
    OutFile,
    ReplyTarget,
    Sender,
    SendResult,
    Settle,
    Wait,
)

__all__ = [
    "Adapter", "AdapterCaps", "Address", "Button", "Buttons", "ChatRef", "ChatType", "Command", "Fatal",
    "HomeChannel", "Identity", "Inbound", "KeyPolicy", "Length", "Listener", "MediaKind", "MediaRef", "OutFile",
    "Outbound", "Outcome", "PlatformSettings", "PlatformSpec", "ReplyTarget", "SendResult", "Sender", "Settle",
    "Sink", "Wait", "address", "session_key",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["adapter", "api", "commands", "config", "cron_host", "inbound", "keys", "pairing", "platforms", "types"]
