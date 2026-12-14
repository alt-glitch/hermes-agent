"""The ids a chat platform hands out, one type each, so a message id can never go where a chat id is
wanted. Each is a `NewType` over `str` (free at run time: a plain string is what the gateway and a
plugin's adapter receive) made by one function that checks it: `chat_id(raw)`, `thread_id(raw)`,
`user_id(raw)`, `platform_message_id(raw)`.

An adapter calls these once, where it reads an id from its platform's payload (or from its own file
of ids it kept); everything after that carries the type. A direct `ChatId(x)` anywhere else is counted
by `scripts/lint/py_types.py` as a way around the check.

Platform ids are opaque: a Telegram chat is a negative integer, a Slack channel `C0123`, a Matrix room
`!abc:server`, an email chat an address, a BlueBubbles chat `iMessage;-;+15550001`. So the check is
not a grammar: an id is text, or an integer taken as its decimal text; anything else (`None`, a
bool, a dict from a payload that changed shape) raises `InvalidPlatformId`. Its content is kept
exactly as the platform sent it: the session key, the ledger and the replies must see the same bytes
`main` saw.
"""

from typing import NewType

ChatId = NewType("ChatId", str)
"""A chat, channel, room, group or DM as the platform names it (`ChatRef.chat_id`)."""
ThreadId = NewType("ThreadId", str)
"""A thread or topic inside a chat (`ChatRef.thread_id`): a Telegram topic, a Slack thread's `ts`."""
UserId = NewType("UserId", str)
"""A person or bot as the platform names them (`Sender.id`)."""
PlatformMessageId = NewType("PlatformMessageId", str)
"""One message as the platform names it (`Inbound.message_id`, `SendResult.message_id`); not a stored
row of Hermes' own (`hermes.core.ids.MessageId`)."""


class InvalidPlatformId(ValueError):
    """A value that cannot be the platform id it was offered as."""

    def __init__(self, kind: str, value: object, reason: str) -> None:
        super().__init__(f"invalid {kind}: {reason}")
        self.kind, self.value, self.reason = kind, value, reason


def _checked(kind: str, value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise InvalidPlatformId(kind, value, f"not text ({type(value).__name__})")
    return str(value)


def chat_id(raw: object) -> ChatId:
    """A chat id from a platform payload; raises `InvalidPlatformId`."""
    return ChatId(_checked("chat id", raw))


def thread_id(raw: object) -> ThreadId:
    """A thread or topic id from a platform payload; raises `InvalidPlatformId`."""
    return ThreadId(_checked("thread id", raw))


def user_id(raw: object) -> UserId:
    """A user id from a platform payload; raises `InvalidPlatformId`."""
    return UserId(_checked("user id", raw))


def platform_message_id(raw: object) -> PlatformMessageId:
    """A message id from a platform payload; raises `InvalidPlatformId`."""
    return PlatformMessageId(_checked("message id", raw))


__all__ = [
    "ChatId",
    "InvalidPlatformId",
    "PlatformMessageId",
    "ThreadId",
    "UserId",
    "chat_id",
    "platform_message_id",
    "thread_id",
    "user_id",
]


Workdir = NewType("Workdir", str)
"""(1.6) A directory where a terminal backend runs a command, as the environment names it (a host path for a backend
on this machine, a path inside a container or a remote host otherwise): never mixed up with a host file path."""
Seconds = NewType("Seconds", float)
"""(1.6) A duration in seconds (a command's deadline)."""


def workdir(raw: str) -> Workdir:
    """*raw* as a working directory: an absolute path (a terminal backend hands back the one Hermes gave it, or its
    own start directory). Raises `ValueError` otherwise."""
    if not isinstance(raw, str) or not raw.startswith("/"):
        raise ValueError(f"a working directory is an absolute path, not {raw!r}")
    return Workdir(raw)


def seconds(raw: float) -> Seconds:
    """*raw* as a duration: a finite, non-negative number of seconds. Raises `ValueError` otherwise."""
    if isinstance(raw, bool) or not isinstance(raw, int | float) or not 0 <= raw < float("inf"):
        raise ValueError(f"a duration is a non-negative number of seconds, not {raw!r}")
    return Seconds(float(raw))
