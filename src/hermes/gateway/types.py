"""The values that cross the adapter boundary, parsed once and frozen.

They are the public platform contract, defined in the plugin SDK (`hermes_plugin.platform`) so Hermes' own
adapters and plugin adapters exchange the same values; this module is their name inside the gateway. The
platform's ids are branded (`ChatId`, `ThreadId`, `UserId`, `PlatformMessageId`, from `hermes_plugin.ids`):
an adapter makes each once from its payload with `ids.chat_id(raw)`, `ids.thread_id(raw)`, ...
"""
from hermes_plugin import ids
from hermes_plugin.ids import ChatId, InvalidPlatformId, PlatformMessageId, ThreadId, UserId
from hermes_plugin.platform import (
    AdapterCaps,
    Button,
    Buttons,
    ChatRef,
    ChatType,
    Choice,
    Decision,
    Identity,
    ImageLinks,
    Inbound,
    Length,
    MediaKind,
    MediaRef,
    Origin,
    OutApproval,
    Outbound,
    Outcome,
    OutFile,
    OutImage,
    OutPictures,
    ReplyTarget,
    Resolution,
    Sender,
    SendResult,
    Settle,
    Sticker,
    Wait,
)

__all__ = [
    "AdapterCaps",
    "Button",
    "Buttons",
    "ChatId",
    "ChatRef",
    "ChatType",
    "Choice",
    "Decision",
    "Identity",
    "ImageLinks",
    "Inbound",
    "InvalidPlatformId",
    "Length",
    "MediaKind",
    "MediaRef",
    "OutApproval",
    "Origin",
    "OutFile",
    "OutImage",
    "OutPictures",
    "Outbound",
    "Outcome",
    "PlatformMessageId",
    "ReplyTarget",
    "Resolution",
    "SendResult",
    "Sender",
    "Settle",
    "Sticker",
    "ThreadId",
    "UserId",
    "Wait",
    "ids",
]
