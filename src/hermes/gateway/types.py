"""The values that cross the adapter boundary, parsed once and frozen.

They are the public platform contract, defined in the plugin SDK (`hermes_plugin.platform`) so Hermes' own
adapters and plugin adapters exchange the same values; this module is their name inside the gateway.
"""
from hermes_plugin.platform import (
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
    "AdapterCaps",
    "Button",
    "Buttons",
    "ChatRef",
    "ChatType",
    "Identity",
    "Inbound",
    "Length",
    "MediaKind",
    "MediaRef",
    "OutFile",
    "Outbound",
    "Outcome",
    "ReplyTarget",
    "SendResult",
    "Sender",
    "Settle",
    "Wait",
]
