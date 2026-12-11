"""AWS event-stream framing (`application/vnd.amazon.eventstream`): bytes in, messages out.

A message is a 12-byte prelude (total length, headers length, CRC32 of those 8 bytes), typed headers,
the payload, and a CRC32 of everything before it. Pure and incremental like `_sse.Decoder`: `feed`
takes any slice of the stream. A checksum that does not match, or lengths that cannot be a message,
raise a classified `ModelError`: a corrupt frame is never read as an event.

`bedrock_event` turns one message into the event a wire's accumulator reads: Converse events as
`{"<eventType>": payload}`, an InvokeModel `chunk` as the Anthropic event its base64 bytes carry, an
exception as a `ModelError`.
"""
from __future__ import annotations

import base64
import binascii
import json
import struct
import uuid
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.model.errors import ModelError, classify

PRELUDE = 12
MAX_MESSAGE = 16 * 1024 * 1024  # AWS's own limit; a larger length means the stream is not framed

HeaderValue = bool | int | bytes | str


@dataclass(frozen=True, slots=True)
class Message:
    headers: Mapping[str, HeaderValue]
    payload: bytes


@dataclass(slots=True)
class Decoder:
    buffer: bytearray = field(default_factory=bytearray)

    def feed(self, chunk: bytes) -> Iterator[Message]:
        self.buffer += chunk
        while len(self.buffer) >= PRELUDE:
            total, headers_length, prelude_crc = struct.unpack_from(">III", self.buffer)
            if zlib.crc32(self.buffer[:8]) != prelude_crc:
                raise _corrupt("prelude checksum mismatch")
            if total < PRELUDE + 4 + headers_length or total > MAX_MESSAGE:
                raise _corrupt(f"impossible message length {total}")
            if len(self.buffer) < total:
                return
            frame = bytes(self.buffer[:total])
            del self.buffer[:total]
            (message_crc,) = struct.unpack_from(">I", frame, total - 4)
            if zlib.crc32(frame[:-4]) != message_crc:
                raise _corrupt("message checksum mismatch")
            yield Message(_headers(frame[PRELUDE:PRELUDE + headers_length]), frame[PRELUDE + headers_length:-4])

    def close(self) -> None:
        """The stream ended: a partial message left over means it was cut."""
        if self.buffer:
            raise ModelError(classify(None, f"event stream cut mid-message ({len(self.buffer)} bytes left)"))


def _corrupt(detail: str) -> ModelError:
    return ModelError(classify(None, f"corrupt AWS event stream: {detail}"))


_FIXED = {2: ">b", 3: ">h", 4: ">i", 5: ">q", 8: ">q"}


def _headers(raw: bytes) -> dict[str, HeaderValue]:
    out: dict[str, HeaderValue] = {}
    at = 0
    try:
        while at < len(raw):
            size = raw[at]
            name = raw[at + 1:at + 1 + size].decode()
            kind = raw[at + 1 + size]
            at += 2 + size
            value: HeaderValue
            if kind in (0, 1):
                value = kind == 0
            elif kind in _FIXED:
                fmt = _FIXED[kind]
                (value,) = struct.unpack_from(fmt, raw, at)
                at += struct.calcsize(fmt)
            elif kind in (6, 7):
                (length,) = struct.unpack_from(">H", raw, at)
                data = raw[at + 2:at + 2 + length]
                value = data.decode() if kind == 7 else data
                at += 2 + length
            elif kind == 9:
                value = str(uuid.UUID(bytes=raw[at:at + 16]))
                at += 16
            else:
                raise _corrupt(f"unknown header type {kind}")
            out[name] = value
    except (IndexError, struct.error, UnicodeDecodeError) as error:
        raise _corrupt(f"bad header block: {error}") from error
    return out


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
