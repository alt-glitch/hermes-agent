"""Server-sent events: bytes in, one JSON object per event out (the WHATWG stream format).

Pure and incremental: `Decoder.feed` takes any slice of the stream, so a chunk boundary inside a line,
a UTF-8 character or a CRLF pair changes nothing.
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Decoder:
    buffer: bytearray = field(default_factory=bytearray)
    data: list[str] = field(default_factory=list)
    done: bool = False

    def feed(self, chunk: bytes) -> Iterator[dict[str, Any]]:
        """The events *chunk* completes. `[DONE]` ends the stream; data that is not a JSON object is
        skipped (keep-alive comments, provider pings)."""
        self.buffer += chunk
        while not self.done:
            line = self._line()
            if line is None:
                return
            yield from self._take(line)

    def close(self) -> Iterator[dict[str, Any]]:
        """The stream ended: a last event without its blank line still counts."""
        if self.buffer and not self.done:
            yield from self._take(self.buffer.decode("utf-8", "replace"))
            self.buffer.clear()
        if not self.done:
            yield from self._take("")

    def _line(self) -> str | None:
        for index, byte in enumerate(self.buffer):
            if byte == 0x0A or (byte == 0x0D and index + 1 < len(self.buffer)):
                end = index + 1 if byte == 0x0A or self.buffer[index + 1] != 0x0A else index + 2
                line = bytes(self.buffer[:index]).decode("utf-8", "replace")
                del self.buffer[:end]
                return line
        return None

    def _take(self, line: str) -> Iterator[dict[str, Any]]:
        if line == "":
            if self.data:
                payload, self.data = "\n".join(self.data), []
                yield from self._event(payload)
            return
        if line.startswith(":"):
            return
        name, _, value = line.partition(":")
        if name == "data":
            self.data.append(value[1:] if value.startswith(" ") else value)

    def _event(self, payload: str) -> Iterator[dict[str, Any]]:
        if payload.strip() == "[DONE]":
            self.done = True
            return
        try:
            event = json.loads(payload)
        except ValueError:
            return
        if isinstance(event, dict):
            yield event
