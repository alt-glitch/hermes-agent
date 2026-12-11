"""AWS event-stream framing (`application/vnd.amazon.eventstream`): bytes in, messages out, through
botocore's `EventStreamBuffer` (boto3's own decoder, as `main` read Bedrock's streams).

`Decoder.feed` takes any slice of the stream. A checksum that does not match, or lengths that cannot be a
message, raise a classified `ModelError`: a corrupt frame is never read as an event. `encode` writes one frame
with string headers, for local stand-ins.

`bedrock_event` turns one message into the event a wire's accumulator reads: Converse events as
`{"<eventType>": payload}`, an InvokeModel `chunk` as the Anthropic event its base64 bytes carry, an
exception as a `ModelError`.
"""

import base64
import binascii
import json
import struct
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from botocore.eventstream import EventStreamBuffer, ParserError

from hermes.model.errors import ModelError, classify

PRELUDE = 12

HeaderValue = bool | int | bytes | str


@dataclass(frozen=True, slots=True)
class Message:
    headers: Mapping[str, HeaderValue]
    payload: bytes


@dataclass(slots=True)
class Decoder:
    buffer: EventStreamBuffer = field(default_factory=EventStreamBuffer)
    pending: int = 0  # bytes fed and not yet part of a whole message

    def feed(self, chunk: bytes) -> Iterator[Message]:
        self.buffer.add_data(chunk)
        self.pending += len(chunk)
        while True:
            try:
                message = self.buffer.next()
            except StopIteration:
                return
            except (ParserError, KeyError, IndexError, ValueError, struct.error) as error:
                raise _corrupt(f"{type(error).__name__}: {error}") from error
            self.pending -= message.prelude.total_length
            yield Message(dict(message.headers), bytes(message.payload))

    def close(self) -> None:
        """The stream ended: a partial message left over means it was cut."""
        if self.pending:
            raise ModelError(classify(None, f"event stream cut mid-message ({self.pending} bytes left)"))


def _corrupt(detail: str) -> ModelError:
    return ModelError(classify(None, f"corrupt AWS event stream: {detail}"))


def encode(headers: Mapping[str, str], payload: bytes) -> bytes:
    """One framed message with string headers: what Bedrock sends (local stand-ins and tests)."""
    block = b"".join(struct.pack(">B", len(name.encode())) + name.encode() + b"\x07"
                     + struct.pack(">H", len(value.encode())) + value.encode() for name, value in headers.items())
    total = PRELUDE + len(block) + len(payload) + 4
    prelude = struct.pack(">II", total, len(block))
    head = prelude + struct.pack(">I", zlib.crc32(prelude)) + block + payload
    return head + struct.pack(">I", zlib.crc32(head))


# Exceptions Bedrock sends inside a 200 stream, with the HTTP status the same failure gets as a reply.
EXCEPTION_STATUS = {
    "throttlingException": 429, "validationException": 400, "accessDeniedException": 403,
    "resourceNotFoundException": 404, "modelTimeoutException": 408, "serviceUnavailableException": 503,
    "internalServerException": 500, "modelNotReadyException": 503, "serviceQuotaExceededException": 429,
}


def bedrock_event(message: Message) -> dict[str, Any] | None:
    """The event *message* carries; None for one that carries nothing to fold (an empty chunk)."""
    kind = message.headers.get(":message-type", "event")
    if kind == "error":
        code = str(message.headers.get(":error-code") or "error")
        raise ModelError(classify(None, f"{code}: {message.headers.get(':error-message') or ''}".strip()))
    try:
        payload = json.loads(message.payload) if message.payload else {}
    except ValueError as error:
        raise _corrupt(f"payload is not JSON: {error}") from error
    if kind == "exception":
        name = str(message.headers.get(":exception-type") or "exception")
        text = payload.get("message") or payload.get("Message") if isinstance(payload, dict) else None
        status = EXCEPTION_STATUS.get(name)  # modelStreamErrorException and unknowns: the stream broke
        raise ModelError(classify(status, f"{name}: {text or message.payload.decode('utf-8', 'replace')}"))
    name = str(message.headers.get(":event-type") or "")
    if name == "chunk":
        raw = payload.get("bytes") if isinstance(payload, dict) else None
        if not raw:
            return None
        try:
            inner = json.loads(base64.b64decode(raw, validate=True))
        except (binascii.Error, ValueError) as error:
            raise _corrupt(f"chunk bytes are not base64 JSON: {error}") from error
        return inner if isinstance(inner, dict) else None
    return {name: payload}
