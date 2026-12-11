"""The ids Hermes passes around, one type each, so a message id can never go where a session id is
wanted. Each is a `NewType` (free at run time, accepted wherever its base type is) made by one
function that checks it: `session_id(text)`, `tool_call_id(text)`, ... Ids Hermes itself mints
have a `new_*` function too.

Build an id only with these functions. The store's row readers may brand what its own file holds
(the file is the authority for its ids); anywhere else a direct `SessionId(x)` is counted by
`scripts/lint/py_types.py` as a way around the check.

The grammars accept every shape `main` ever minted (timestamp ids, `local-<hex>`, `cron_<job>_<ts>`,
`bg_`, `api_`, `run_`, uuids; legacy job ids like `job-1`), and refuse what can do harm where an id
becomes part of a file name or a log line: empty text, whitespace, control characters, path
separators, more than 256 characters.
"""

import os
import re
from datetime import datetime
from typing import Final, NewType

SessionId = NewType("SessionId", str)
"""One conversation segment: a `sessions.id` in `state.db`."""
MessageId = NewType("MessageId", int)
"""One stored message row: `messages.id` in `state.db` (a positive integer)."""
MessageUid = NewType("MessageUid", str)
"""A message's stable identity across compaction copies: `messages.message_uid`."""
TurnId = NewType("TurnId", str)
"""One user turn of a conversation, as a client names it."""
ToolCallId = NewType("ToolCallId", str)
"""A tool call's id as the model (provider) minted it; its result answers this id."""
ProviderId = NewType("ProviderId", str)
"""A canonical provider name (`openrouter`, `anthropic`); `endpoint.provider_id` folds aliases."""
ModelId = NewType("ModelId", str)
"""The model name a provider is sent (`anthropic/claude-sonnet-4.5`)."""
JobId = NewType("JobId", str)
"""A cron job."""
TaskId = NewType("TaskId", str)
"""A kanban task."""
DelegationId = NewType("DelegationId", str)
"""A background delegation: `async_delegations.delegation_id` in `state.db` (`deleg_<hex>`, or the
`delegate_task` call's own id)."""

MAX_ID_CHARS: Final = 256


class InvalidId(ValueError):
    """Text that cannot be the id it was offered as."""

    def __init__(self, kind: str, value: object, reason: str) -> None:
        super().__init__(f"invalid {kind}: {reason}")
        self.kind, self.value, self.reason = kind, value, reason


# Printable, no whitespace, no path separator, does not start with `.` or `-` (never a hidden
# file name or a command-line flag).
_TOKEN: Final = re.compile(r"[^\s/\\.\-\x00-\x1f\x7f][^\s/\\\x00-\x1f\x7f]*")
_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")
_OPAQUE: Final = re.compile(r"[^\s\x00-\x1f\x7f]+")
_PRINTABLE: Final = re.compile(r"[^\x00-\x1f\x7f]+")


def _checked(kind: str, value: object, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str):
        raise InvalidId(kind, value, f"not text ({type(value).__name__})")
    if not value:
        raise InvalidId(kind, value, "empty")
    if len(value) > MAX_ID_CHARS:
        raise InvalidId(kind, value, f"longer than {MAX_ID_CHARS} characters")
    if not pattern.fullmatch(value):
        raise InvalidId(kind, value, f"{value!r} has a character an id cannot hold")
    return value


def session_id(text: object) -> SessionId:
    """A session id from text a user, a client or a file gave; raises `InvalidId`."""
    return SessionId(_checked("session id", text, _TOKEN))


def stored_session_id(text: object) -> SessionId:
    """A session id as `main` or a client may already have stored it: any printable text up to `MAX_ID_CHARS`
    (whitespace and a leading `.` or `-` included, which `session_id` refuses for new ids). For looking up and
    reserving rows by the id a caller names, never for minting one or naming a file."""
    return SessionId(_checked("session id", text, _PRINTABLE))


def message_id(value: object) -> MessageId:
    """A stored message's row id; raises `InvalidId` for anything but a positive integer."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise InvalidId("message id", value, "not a positive integer")
    return MessageId(value)


def message_uid(text: object) -> MessageUid:
    return MessageUid(_checked("message uid", text, _TOKEN))


def turn_id(text: object) -> TurnId:
    return TurnId(_checked("turn id", text, _TOKEN))


def tool_call_id(text: object) -> ToolCallId:
    """A provider's tool-call id. Providers mint their own alphabets (`call_`, `toolu_`, base64
    with `=`), so only emptiness, whitespace, control characters and length are refused."""
    return ToolCallId(_checked("tool call id", text, _OPAQUE))


def model_id(text: object) -> ModelId:
    """A model name as configured: surrounding whitespace is dropped; inner text is kept as typed
    (local model names hold spaces and colons); empty or control characters are refused."""
    name = text.strip() if isinstance(text, str) else text
    return ModelId(_checked("model id", name, _PRINTABLE))


def job_id(text: object) -> JobId:
    """A cron job id: `main` mints 12 hex digits; users and older builds wrote names like `job-1`."""
    return JobId(_checked("job id", text, _NAME))


def delegation_id(text: object) -> DelegationId:
    """A background delegation's id (`deleg_` and 8 hex digits when minted, or the tool call's id)."""
    return DelegationId(_checked("delegation id", text, _OPAQUE))


def task_id(text: object) -> TaskId:
    """A kanban task id (`t_` and 8 hex digits when minted; older boards hold other names)."""
    return TaskId(_checked("task id", text, _NAME))


def new_session_id(now: datetime | None = None, *, hex_digits: int = 6) -> SessionId:
    """`YYYYmmdd_HHMMSS_<hex>`, `main`'s shape: interactive surfaces use 6 hex digits, the gateway
    8. *now* pins the stamp to a clock the caller already read, so the id and the row agree."""
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    return SessionId(f"{stamp}_{os.urandom((hex_digits + 1) // 2).hex()[:hex_digits]}")


def new_local_session_id() -> SessionId:
    """`local-` and 64 hex digits: the id `main`'s CLI gives a conversation it starts itself."""
    return SessionId("local-" + os.urandom(32).hex())


def new_job_id() -> JobId:
    return JobId(os.urandom(6).hex())


def new_task_id() -> TaskId:
    return TaskId("t_" + os.urandom(4).hex())
