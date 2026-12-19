"""An oversized tool result is saved under the profile's `cache/spillover/` and replaced by a notice
holding a preview and the path, so the model can page the whole of it with read_file.

`Budget` is how much room tool results get: one result, and all the results of one batch of calls
(`main`'s turn budget), both scaled down for a model with a small context window.

The size test runs on the result as given. The saved file is laid out for paging: a JSON result
written verbatim would be one line of escaped newlines that offset/limit cannot page, so its
dominant multi-line string is unwrapped and its other fields go in metadata blocks around it.
"""

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_RESULT_CHARS = 100_000
DEFAULT_BATCH_CHARS = 200_000
CHARS_PER_TOKEN = 4      # the estimator's ratio; a smaller one would under-protect a small model
_RESULT_SHARE, _BATCH_SHARE = 0.15, 0.30
_MIN_RESULT_CHARS, _MIN_BATCH_CHARS = 8_000, 16_000
PERSISTED_TAG = "<persisted-output>"
_PREVIEW_CHARS = 1_500
_TAIL_CHARS = 400        # the least of a command's output end a preview keeps
_MARKER_ROOM = 96        # what the elision marker may take out of the preview budget
_STEM_MAX = 120
_ENVELOPE_KEYS = frozenset({"result", "structuredContent", "_meta"})


@dataclass(frozen=True, slots=True)
class Budget:
    """Characters of tool output the model is sent: one result (`per_result`) and one batch of calls
    together (`per_batch`). The defaults suit a large window; `for_window` scales both to a share of a
    smaller one (`main`'s `budget_for_context_window`, #23767: on a 65K-token model one 100K-character
    result could fill the window by itself), floored so a usable preview always survives."""

    per_result: int = DEFAULT_RESULT_CHARS
    per_batch: int = DEFAULT_BATCH_CHARS

    @classmethod
    def for_window(cls, context_length: int | None) -> Budget:
        if not context_length or context_length <= 0:
            return cls()
        chars = context_length * CHARS_PER_TOKEN
        return cls(per_result=max(_MIN_RESULT_CHARS, min(int(chars * _RESULT_SHARE), DEFAULT_RESULT_CHARS)),
                   per_batch=max(_MIN_BATCH_CHARS, min(int(chars * _BATCH_SHARE), DEFAULT_BATCH_CHARS)))


@dataclass(frozen=True, slots=True)
class Limit:
    """The room a result went over (harness 6): one result's (`chars`), or that of its batch's results together."""

    chars: int
    batch: bool = False

    def sentence(self) -> str:
        if self.batch:
            return f"The results of one batch of tool calls may be at most {self.chars:,} characters together."
        return f"One result may be at most {self.chars:,} characters."


@dataclass(frozen=True, slots=True)
class _Layout:
    """The saved file: `before + body + after`, where only `body` is the result's own text."""

    body: str
    before: str = ""
    after: str = ""
    command: bool = False    # a command's result: its error line is at the end of `body`

    @property
    def text(self) -> str:
        return f"{self.before}{self.body}{self.after}"


def cap(content: str, tool: str, call_id: str, threshold: float, home: Path, limit: Limit | None = None) -> str:
    """*content* when it fits *threshold*, else the saved-output notice naming *limit* (default: one result of
    *threshold* characters), or an inline cut when no file could be written."""
    if len(content) <= threshold:
        return content
    layout = _layout(content)
    preview, cut = _preview(layout)
    saved = _save(home / "cache" / "spillover", _file_name(call_id), layout.text)
    if saved is not None:
        return _notice(preview, cut, len(layout.text), saved, limit or Limit(int(threshold)))
    logger.info("inline-truncating large tool result: %s (%d chars)", tool, len(content))
    return (f"{preview}\n\n[Truncated: tool response was {len(content):,} chars. "
            "Full output could not be saved to sandbox.]")


def _layout(content: str) -> _Layout:
    try:
        payload = json.loads(content)
    except ValueError:
        return _Layout(content)
    if not isinstance(payload, dict) or not payload:
        return _Layout(content)
    if "result" in payload and set(payload) <= _ENVELOPE_KEYS:
        return _envelope(content, payload)
    return _dominant_string(content, payload)


def _envelope(content: str, payload: dict[str, Any]) -> _Layout:
    """An MCP-style envelope: the `result` text, then its structured siblings for the model."""
    text = payload["result"]
    if not isinstance(text, str) or not text:
        return _Layout(content)
    siblings = {key: value for key, value in payload.items() if key != "result"}
    if not siblings:
        return _Layout(text)
    return _Layout(text, after=f"\n\n{_block('mcp-result-metadata', siblings)}\n")


def _dominant_string(content: str, payload: dict[str, Any]) -> _Layout:
    """Unwrap the longest string when it is multi-line, NUL-free (read_file calls a NUL binary) and
    at least half the payload. Scalar fields go before it so the preview keeps `exit_code` and
    `error`; lists and dicts go after it so they cannot crowd the text out of the preview."""
    strings = [(key, value) for key, value in payload.items() if isinstance(value, str)]
    if not strings:
        return _Layout(content)
    key, text = max(strings, key=lambda item: len(item[1]))
    if "\n" not in text or "\x00" in text or len(text) < len(content) / 2:
        return _Layout(content)
    scalars: dict[str, Any] = {"text_field": key}
    nested: dict[str, Any] = {}
    for name, value in payload.items():
        if name != key:
            (nested if isinstance(value, (dict, list)) else scalars)[name] = value
    after = f"\n\n{_block('tool-result-metadata', nested)}\n" if nested else ""
    return _Layout(text, before=f"{_block('tool-result-metadata', scalars)}\n\n", after=after,
                   command="exit_code" in payload)


def _block(tag: str, fields: dict[str, Any]) -> str:
    return f"<{tag}>\n{json.dumps(fields, ensure_ascii=False, indent=1, sort_keys=True, default=str)}\n</{tag}>"


def _preview(layout: _Layout, limit: int = _PREVIEW_CHARS) -> tuple[str, bool]:
    """The first *limit* characters, cut at a line end; a command keeps the end of its output too."""
    if layout.command and (framed := _head_and_tail(layout, limit)) is not None:
        return framed, True
    text = layout.text
    return (text, False) if len(text) <= limit else (_cut(text, limit), True)


def _head_and_tail(layout: _Layout, limit: int) -> str | None:
    """`before`, the head of `body`, an elision marker and its tail (a whole-line tail of at
    least a fifth of the room); None when the body fits or there is no room for both ends."""
    room, body = limit - len(layout.before), layout.body
    if len(body) <= room:
        return None
    tail = body[-min(len(body), max(_TAIL_CHARS, room // 5)):]
    if "\n" in tail[:-1]:
        tail = tail[tail.index("\n") + 1:]
    head_room = room - len(tail) - _MARKER_ROOM
    if head_room <= 0 or len(body) - len(tail) <= head_room:
        return None
    head = _cut(body, head_room)
    elided = len(body) - len(head) - len(tail)
    return f"{layout.before}{head}\n[... {elided:,} chars elided ...]\n{tail}"


def _cut(text: str, limit: int) -> str:
    """`text[:limit]`, back to its last line end when that keeps more than half."""
    piece = text[:limit]
    newline = piece.rfind("\n")
    return piece[:newline + 1] if newline > limit // 2 else piece


def _file_name(call_id: str) -> str:
    """The call id when it is a safe file name; else its safe part plus a digest of the original,
    so two ids that sanitize alike never share a file."""
    raw = str(call_id or "tool_result")
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw).strip("._-")
    if stem == raw and len(stem) <= _STEM_MAX:
        return f"{stem}.txt"
    short = (stem or "tool_result")[:_STEM_MAX].rstrip("._-") or "tool_result"
    return f"{short}_{hashlib.sha256(raw.encode()).hexdigest()[:12]}.txt"


def _save(directory: Path, name: str, text: str) -> str | None:
    """The path once the bytes on disk are known to be whole: the notice must never point the model
    at a file a full disk cut short."""
    data = text.encode("utf-8", errors="replace")
    path = directory / name
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if path.read_bytes() == data:
            return str(path)
    except OSError as exc:
        logger.warning("spill write for %s failed: %s", name, exc)
        return None
    path.unlink(missing_ok=True)
    return None


def _notice(preview: str, cut: bool, size: int, path: str, limit: Limit) -> str:
    kib = size / 1024
    size_text = f"{kib / 1024:.1f} MB" if kib >= 1024 else f"{kib:.1f} KB"
    return (f"{PERSISTED_TAG}\n"
            f"This tool result was too large ({size:,} characters, {size_text}). {limit.sentence()}\n"
            f"Full output saved to: {path}\n"
            "Use the read_file tool with offset and limit to access specific sections of this output.\n"
            "Recovery: page through the saved file with read_file (offset/limit) or process it with execute_code — "
            "do NOT re-request the same data from the remote API; the archive is kept while this session's transcript "
            "references it. If it is missing, inspect the current state before retrying — the call that produced it "
            "may already have taken effect.\n\n"
            f"Preview (first {len(preview)} chars):\n" + preview + ("\n..." if cut else "") + "\n</persisted-output>")
