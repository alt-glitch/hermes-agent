"""An oversized tool result is saved under the profile's `cache/spillover/` and replaced by a preview
and the path, so the model can page it with read_file instead of losing it.

Port of the old `tools/results.py` persistence for host-side backends: the size test runs on the raw
result; the file holds the pageable text (a JSON result's longest multi-line string unwrapped, its
other fields in metadata blocks); the preview is cut from redacted text. The retention sweep of old
spill files is not ported.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any, NamedTuple

from hermes.core.redact import RedactPolicy, Redactor

logger = logging.getLogger(__name__)

DEFAULT_RESULT_CHARS = 100_000
PREVIEW_CHARS = 1_500
_TAIL_CHARS, _MARKER_SLACK = 400, 96
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]+")
_META, _META_END = "<tool-result-metadata>", "</tool-result-metadata>"
_ENVELOPE, _ENVELOPE_END = "<mcp-result-metadata>", "</mcp-result-metadata>"
_ENVELOPE_KEYS = frozenset({"result", "structuredContent", "_meta"})


class Page(NamedTuple):
    """A spill file laid out as `lead + text + trail`; only `text` is the result's own text."""

    text: str
    lead: str = ""
    trail: str = ""
    command_output: bool = False

    @property
    def content(self) -> str:
        return f"{self.lead}{self.text}{self.trail}"


def _meta_block(fields: dict[str, Any]) -> str:
    return f"{_META}\n{json.dumps(fields, ensure_ascii=False, indent=1, sort_keys=True, default=str)}\n{_META_END}"


def _tool_json(content: str, payload: dict[str, Any]) -> Page:
    """Unwrap the longest string when it is multi-line, NUL-free and at least half the payload: its scalar
    keys go before it (they stay in the preview), lists and dicts after it."""
    strings = [(k, v) for k, v in payload.items() if isinstance(v, str)]
    if not strings:
        return Page(content)
    key, text = max(strings, key=lambda kv: len(kv[1]))
    if "\n" not in text or "\x00" in text or len(text) < len(content) / 2:
        return Page(content)
    header, trailer = {"text_field": key}, {}
    for name, value in payload.items():
        if name != key:
            (trailer if isinstance(value, (dict, list)) else header)[name] = value
    trail = f"\n\n{_meta_block(trailer)}\n" if trailer else ""
    return Page(text, lead=f"{_meta_block(header)}\n\n", trail=trail, command_output="exit_code" in payload)


def pageable(content: str) -> Page:
    try:
        payload = json.loads(content)
    except (TypeError, ValueError):
        return Page(content)
    if not isinstance(payload, dict) or not payload:
        return Page(content)
    if "result" not in payload or not set(payload) <= _ENVELOPE_KEYS:
        return _tool_json(content, payload)
    text = payload["result"]
    if not isinstance(text, str) or not text:
        return Page(content)
    extras = {k: v for k, v in payload.items() if k != "result"}
    if not extras:
        return Page(text)
    meta = json.dumps(extras, ensure_ascii=False, indent=1, sort_keys=True, default=str)
    return Page(text, trail=f"\n\n{_ENVELOPE}\n{meta}\n{_ENVELOPE_END}\n")


def head_preview(content: str, max_chars: int = PREVIEW_CHARS) -> tuple[str, bool]:
    if len(content) <= max_chars:
        return content, False
    last_nl = content.rfind("\n", 0, max_chars)
    return content[:last_nl + 1 if last_nl > max_chars // 2 else max_chars], True


def head_tail_preview(page: Page, max_chars: int = PREVIEW_CHARS) -> tuple[str, bool] | None:
    """Command output keeps a tail window too: a failing build's error line sits at the end."""
    if not page.command_output:
        return None
    lead, output = page.lead, page.text
    if len(output) <= max_chars - len(lead):
        return None
    tail = output[-min(len(output), max(_TAIL_CHARS, (max_chars - len(lead)) // 5)):]
    if "\n" in tail[:-1]:
        tail = tail[tail.index("\n") + 1:]
    budget = max_chars - len(lead) - len(tail) - _MARKER_SLACK
    if budget <= 0 or len(output) - len(tail) <= budget:
        return None
    head = output[:budget]
    if (last_nl := head.rfind("\n")) > budget // 2:
        head = head[:last_nl + 1]
    hidden = len(output) - len(head) - len(tail)
    return f"{lead}{head}\n[... {hidden:,} chars elided ...]\n{tail}", True


def filename(call_id: str) -> str:
    raw = str(call_id or "tool_result")
    stem = _UNSAFE.sub("_", raw).strip("._-")
    changed, stem = stem != raw, stem or "tool_result"
    if changed or len(stem) > 120:
        stem = f"{stem[:120].rstrip('._-') or 'tool_result'}_{hashlib.sha256(raw.encode()).hexdigest()[:12]}"
    return f"{stem}.txt"


def _write(directory: Path, name: str, content: str) -> str | None:
    """Written, then read back: a partly flushed file must never be named as the saved output."""
    data = content.encode("utf-8", errors="replace")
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


def _message(preview: str, more: bool, size: int, path: str) -> str:
    kb = size / 1024
    size_text = f"{kb / 1024:.1f} MB" if kb >= 1024 else f"{kb:.1f} KB"
    return ("<persisted-output>\n"
            f"This tool result was too large ({size:,} characters, {size_text}).\n"
            f"Full output saved to: {path}\n"
            "Use the read_file tool with offset and limit to access specific sections of this output.\n"
            "Recovery: page through the saved file with read_file (offset/limit) or process it with execute_code — "
            "do NOT re-request the same data from the remote API; the archive is kept while this session's transcript "
            "references it. If it is missing, inspect the current state before retrying — the call that produced it "
            "may already have taken effect.\n\n"
            f"Preview (first {len(preview)} chars):\n" + preview + ("\n..." if more else "") + "\n</persisted-output>")


def cap(content: str, tool: str, call_id: str, threshold: float, home: Path) -> str:
    """*content* when it fits *threshold*, else the saved-output block (or an inline cut when no file
    could be written)."""
    if len(content) <= threshold:
        return content
    page = pageable(content)
    redactor = Redactor(RedactPolicy(enabled=False))
    shown = page._replace(text=str(redactor.redact(page.text)), lead=str(redactor.redact(page.lead)),
                          trail=str(redactor.redact(page.trail)))
    preview, more = head_tail_preview(shown) or head_preview(shown.content)
    path = _write(home / "cache" / "spillover", filename(call_id), page.content)
    if path is not None:
        return _message(preview, more, len(page.content), path)
    logger.info("inline-truncating large tool result: %s (%d chars)", tool, len(content))
    return (f"{preview}\n\n[Truncated: tool response was {len(content):,} chars. "
            "Full output could not be saved to sandbox.]")
