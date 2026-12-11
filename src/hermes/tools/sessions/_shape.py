"""Stored rows as the model reads them: slimmed, capped, and strictly redacted when a search
surfaced them (recalled text re-enters unrelated conversations, so the user's redaction opt-out
does not apply to it)."""
from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import Any

from hermes.core.clock import safe_strftime
from hermes.core.redact import Mode, Redactor, RedactPolicy
from hermes.core.text import strip_ansi
from hermes.tools.sessions._db import Row

TOOL_ARGS_PREVIEW = 200
ANCHOR_TOOL_ARGS = 2000
_DATA_URL = re.compile(r"data:[^\s,]*;base64,")
_DATA_URL_PLACEHOLDER = "[inline data omitted]"
_MARKED = re.compile(r">>>(.*?)<<<", re.DOTALL)
_SNIPPET_BEFORE, _SNIPPET_AFTER = 100, 200
_STRICT = Mode(force=True, urls=True)
_PREVIEW_CHARS = 60
# A compaction carrier: the notice envelope (`hermes.agent.notices`), or `main`'s bracket forms.
COMPACTION_PREFIXES = ('<hermes-notice kind="compaction" ', "[CONTEXT COMPACTION", "[CONTEXT SUMMARY]:")


@dataclass(frozen=True, slots=True)
class Shaper:
    zone: tzinfo
    redactor: Redactor = field(default_factory=lambda: Redactor(RedactPolicy(enabled=True)))

    def strict(self, text: object) -> str:
        return str(self.redactor.redact("" if text is None else str(text), _STRICT))

    def value(self, value: Any) -> Any:
        """Every string leaf redacted, the shape kept; an inline base64 image is dropped outright."""
        if isinstance(value, str):
            return _DATA_URL_PLACEHOLDER if _DATA_URL.match(value) else self.strict(value)
        if isinstance(value, (list, tuple)):
            return [self.value(v) for v in value]
        if isinstance(value, dict):
            return {k: self.value(v) for k, v in value.items()}
        return value

    def calls(self, calls: Sequence[Any]) -> list[Any]:
        out = []
        for call in calls:
            fn = call.get("function") if isinstance(call, dict) else None
            if isinstance(fn, dict) and fn.get("arguments") is not None:
                call = {**call, "function": {**fn, "arguments": self.value(fn["arguments"])}}
            out.append(call)
        return out

    def message(self, m: Row, *, anchor: int | None = None, cap: int | None = None, derived: bool = False,
                anchor_args: int | None = ANCHOR_TOOL_ARGS) -> dict[str, Any]:
        """One row; `content` stays even when empty (a turn that only called tools)."""
        content = strip_ansi(m.content) if isinstance(m.content, str) and "\x1b" in m.content else m.content
        if derived:
            content = self.value(content)
        entry: dict[str, Any] = {"id": m.id, "role": m.role, "content": content, "timestamp": m.timestamp}
        entry.update((k, v) for k, v in (("tool_name", m.tool_name), ("tool_calls", m.tool_calls),
                                          ("tool_call_id", m.tool_call_id)) if v)
        is_anchor = anchor is not None and m.id == anchor
        if m.tool_calls:
            calls = self.calls(m.tool_calls) if derived else list(m.tool_calls)
            limit = anchor_args if is_anchor else TOOL_ARGS_PREVIEW
            entry["tool_calls"] = _slim(calls, limit) if limit is not None else calls
        if is_anchor:
            entry["anchor"] = True
        if cap and isinstance(content, str) and len(content) > cap:
            entry.update(content=content[:cap] + "…", content_truncated=True, original_content_chars=len(content))
        return entry

    def snippet(self, fts_snippet: str, anchor: Row | None) -> str:
        """The hit's snippet rebuilt from the redacted anchor: an index snippet cannot be redacted
        after the fact (a highlight inside a token, or a crop, breaks the token's pattern), so only
        its highlighted terms are kept."""
        if anchor is None:
            return ""
        terms = [t for t in dict.fromkeys(_MARKED.findall(fts_snippet or "")) if t.strip()]
        sources = [text_of(self.value(anchor.content))]
        if anchor.tool_calls:
            sources.append(json.dumps(self.calls(anchor.tool_calls), ensure_ascii=False))
        probes = terms or [(fts_snippet or "").strip(". ")[:20]]
        text, pos = sources[0], -1
        for candidate in sources:
            lowered = candidate.lower()
            pos = min((i for i in (lowered.find(p.lower()) for p in probes if p) if i >= 0), default=-1)
            if pos >= 0:
                text = candidate
                break
        start = max(0, pos - _SNIPPET_BEFORE) if pos >= 0 else 0
        end = min(len(text), max(pos, 0) + _SNIPPET_AFTER)
        window = text[start:end]
        if terms:
            pattern = "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))
            window = re.sub(pattern, lambda m: f">>>{m.group(0)}<<<", window, flags=re.IGNORECASE)
        return ("..." if start else "") + window + ("..." if end < len(text) else "")

    def when(self, ts: Any) -> str:
        if ts is None:
            return "unknown"
        if isinstance(ts, str) and not ts.replace(".", "").replace("-", "").isdigit():
            return ts
        try:
            return safe_strftime(datetime.fromtimestamp(float(ts), self.zone), "%B %d, %Y at %I:%M %p")
        except (ValueError, OverflowError, OSError):
            return str(ts)

    def preview(self, first_user: str | None) -> str:
        """A browse row's preview: the first user message on one line, cut at 60 characters. A cut
        through a fixed-length key would leave it too short for its pattern, so the cut word goes."""
        text = " ".join((first_user or "").lstrip().replace("\r", " ").split("\n"))[:63].strip()
        if len(text) > _PREVIEW_CHARS:
            text = re.sub(r"\S*$", "", text[:_PREVIEW_CHARS]) + "..."
        return self.strict(text)


def text_of(content: Any) -> str:
    """The searchable text of a body: a string as is, a content-part list's text parts joined."""
    if isinstance(content, list):
        return " ".join(p["text"] for p in content if isinstance(p, dict) and isinstance(p.get("text"), str))
    return "" if content is None else str(content)


def is_compaction(content: Any) -> bool:
    return isinstance(content, str) and bool(content) and content.lstrip().startswith(COMPACTION_PREFIXES)


def _slim(calls: list[Any], cap: int) -> list[Any]:
    """Each call's arguments cut to `cap` characters, after redaction so a cut never splits a secret."""
    out = []
    for call in calls:
        fn = call.get("function") if isinstance(call, dict) else None
        args = fn.get("arguments") if isinstance(fn, dict) else None
        if args is not None and not isinstance(args, str):
            args = json.dumps(args, ensure_ascii=False)
        if isinstance(fn, dict) and args is not None and len(args) > cap:
            call = {**call, "function": {**fn, "arguments": args[:cap] + "…"}}
        out.append(call)
    return out
