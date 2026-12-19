"""Whether a forwarded event stream needs the one `data: [DONE]` it left out (`main`'s `sse_done.py`).

Strict OpenAI clients read a stream without `data: [DONE]` as cut short, and some Nous streams end
without it (`main` ce7f805869). The proxy forwards every byte unchanged and watches them here; after a
clean end of the upstream body it appends one `[DONE]` frame, only when an event finished a choice
(`finish_reason` set) or said `lastOne`, and never after an error event, an unreadable event, an
interrupted stream, or a stream that already sent `[DONE]`. Lines split on LF (a CR before it is
dropped); the `data:` lines of one event are joined with LF before the JSON is read (`main`
93591eccb5: one event over several lines is not two broken ones).
"""

import json
from dataclasses import dataclass, field

DONE_FRAME = b"data: [DONE]\n\n"
_ERROR_FINISHES = frozenset({"error", "provider_error"})


@dataclass(slots=True)
class DoneWatch:
    interrupted: bool = False
    _done: bool = False
    _finished: bool = False
    _blocked: bool = False                         # an error event or an unreadable one
    _buffer: bytearray = field(default_factory=bytearray, repr=False)
    _data: list[bytes] = field(default_factory=list, repr=False)

    def feed(self, chunk: bytes) -> None:
        self._buffer.extend(chunk)
        while (end := self._buffer.find(b"\n")) >= 0:
            line = bytes(self._buffer[:end])
            del self._buffer[:end + 1]
            self._line(line)

    def append_done(self) -> bool:
        """After a clean end of the body: whether to send the one `[DONE]` frame."""
        if self.interrupted or self._done or self._blocked:
            return False
        if self._buffer:                          # a last line without its newline
            self._line(bytes(self._buffer))
            self._buffer.clear()
        self._event()                             # a last event without its blank line
        return self._finished and not (self._done or self._blocked)

    def _line(self, line: bytes) -> None:
        line = line.removesuffix(b"\r")
        if not line:
            self._event()
        elif line.startswith(b"data:"):
            self._data.append(line[5:].strip())

    def _event(self) -> None:
        if not self._data:
            return
        payload = b"\n".join(self._data).strip()
        self._data = []
        if payload == b"[DONE]":
            self._done = True
            return
        if not payload:
            return
        try:
            event = json.loads(payload)
        except ValueError:
            self._blocked = True
            return
        if not isinstance(event, dict):
            return
        if event.get("error") is not None:
            self._blocked = True
            return
        # Relabelled upstreams send `"lastOne": 1` or `"true"` too.
        if event.get("lastOne") in (True, 1, "true"):
            self._finished = True
        choices = event.get("choices")
        for choice in choices if isinstance(choices, list) else ():
            reason = choice.get("finish_reason") if isinstance(choice, dict) else None
            if reason is not None:
                self._finished = True
                if isinstance(reason, str) and reason.lower() in _ERROR_FINISHES:
                    self._blocked = True


def is_event_stream(content_type: str | None) -> bool:
    return "text/event-stream" in (content_type or "").lower()
