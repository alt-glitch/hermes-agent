"""What a transcript row is, as compaction sees it: a real user turn or scaffolding, a summary
carrier (recognised by its text, as `main` does, so a resumed session finds it again), the role a
strict template counts, the call a tool row answers. Plus the elision marker and the redaction
every text crossing into a summary goes through."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from functools import cache
from typing import Any

from hermes.agent.compaction._policy import texts
from hermes.agent.memory import unfenced
from hermes.agent.notices import user_typed
from hermes.core.redact import Mode, Redactor

Row = Mapping[str, Any]
IMAGE_PARTS = frozenset({"image", "image_url", "input_image"})
_PARAPHRASE_WINDOW = 400


@cache
def _redactor() -> Redactor:
    return Redactor()


def redact(text: str) -> str:
    """Strict: text that crosses into a summary persists and re-enters every later prompt."""
    return str(_redactor().redact(text, Mode(force=True, urls=True))) if text else ""


def as_written(row: Row) -> Row:
    """*row* without the recalled memory fenced onto a user's message (`hermes.agent.memory`)."""
    content = row.get("content")
    if row.get("role") != "user" or not isinstance(content, str):
        return row
    clean = unfenced(content)
    return row if clean == content.rstrip() else {**row, "content": clean}


def text_of(row: Row) -> str:
    content = row.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") for p in content if isinstance(p, Mapping))
    return ""


def snapshot_section() -> re.Pattern[str]:
    post = texts()["post"]
    headings = "|".join(re.escape(h) for h in (post["snapshot_heading"], post["legacy_heading"]))
    return re.compile(rf"(?ms)^(?:{headings})\s*\n.*?(?=^## |\Z)")


def mark(text: str, key: str) -> str:
    """The frame string *key* as *text* holds it: the envelope's, else `main`'s bracket one (rows
    stored before the envelope). The envelope's end contains the old end line, so it is looked for first."""
    frame = texts()["frame"]
    return frame[key] if frame[key] in text else frame["legacy"][key]


def _has_prefix(text: str, paraphrased: bool) -> bool:
    frame = texts()["frame"]
    if text.startswith((frame["prefix"], frame["sentence"], frame["legacy_prefix"], *frame["historical_prefixes"])):
        return True
    marker = frame["marker_prefix"]
    if not (paraphrased and text.startswith(marker)):
        return False
    window = text[len(marker):len(marker) + _PARAPHRASE_WINDOW].lower()
    return any(t in window for t in ("compacted", "handoff")) and bool(snapshot_section().search(text))


def is_carrier(row: Row) -> bool:
    """A row that holds a compaction summary, standalone or merged into a kept row."""
    if row.get("_compressed_summary"):
        return True
    text = text_of(row).lstrip()
    paraphrased = row.get("role") == "assistant" and not row.get("tool_calls")
    delimiter = mark(text, "delimiter")
    if delimiter in text:
        return _has_prefix(text.split(delimiter, 1)[1].lstrip(), paraphrased)
    return _has_prefix(text, paraphrased)


def prior_content(row: Row) -> dict[str, Any] | None:
    """A carrier without its summary: the kept row's own text, or None when it held only the summary."""
    if not is_carrier(row):
        return dict(row)
    text = text_of(row)
    delimiter, header, end = mark(text, "delimiter"), mark(text, "prior_header"), mark(text, "end")
    if delimiter in text:
        prior = text.split(delimiter, 1)[0].strip()
        prior = prior[len(header):].lstrip() if prior.startswith(header) else prior
    elif end in text:
        prior = text.split(end, 1)[1].lstrip()
    else:
        prior = ""
    if not prior:
        return None
    unwrapped = {**row, "content": prior}
    unwrapped.pop("_compressed_summary", None)
    return unwrapped


def strip_prefix(text: str) -> str:
    """The summary a carrier holds: no prior content, prefix or end marker."""
    frame = texts()["frame"]
    text = text.strip()
    if (delimiter := mark(text, "delimiter")) in text:
        text = text.split(delimiter, 1)[1].strip()
    for prefix in (frame["prefix"], frame["sentence"], frame["legacy_prefix"], *frame["historical_prefixes"],
                   frame["marker_prefix"]):
        if text.startswith(prefix):
            text = text[len(prefix):].lstrip()
            break
    return text[:end].rstrip() if (end := text.find(mark(text, "end"))) >= 0 else text


def summary_body(text: str) -> str:
    """`strip_prefix`, and without the archive list (it stays on the stored row only)."""
    text, heading = strip_prefix(text), texts()["post"]["archive_heading"]
    if heading not in text:
        return text
    pattern = r"\n*" + re.escape(heading) + r"(?:\n- [^\n]*cache/pruned/[A-Za-z0-9_.-]+)+(?=\n|$)"
    return re.sub(pattern, "", text).rstrip()


def with_prefix(body: str) -> str:
    prefix = texts()["frame"]["prefix"]
    body = strip_prefix(body)
    return f"{prefix}\n{body}" if body else prefix


def is_synthetic_user(row: Row) -> bool:
    """Scaffolding in a user row: a summary, a nudge, a notice; never the user's own words."""
    if row.get("role") != "user":
        return False
    if is_carrier(row):
        return True
    text, synthetic = text_of(row).strip(), texts()["synthetic"]
    return text in synthetic["texts"] or text.startswith(tuple(synthetic["prefixes"])) or not user_typed(text)


def is_real_user(row: Row) -> bool:
    return row.get("role") == "user" and bool(text_of(row).strip()) and not is_synthetic_user(row)


def quoted_user(row: Row, text: str) -> bool:
    """A real user row whose words (*text*, as typed) are quoted back verbatim (notices and steers are not)."""
    return is_real_user(row) and bool(text.strip()) and user_typed(text) and \
        not text.lstrip().startswith(tuple(texts()["synthetic"]["quoted_prefixes"]))


def visible_role(row: Row) -> str | None:
    """The role a strict alternation template counts; tool rows and call rows do not count."""
    role = row.get("role")
    return None if role == "tool" or (role == "assistant" and row.get("tool_calls")) else role


def last_real_user(rows: Sequence[Row], start: int = 0) -> int:
    return next((i for i in range(len(rows) - 1, start - 1, -1) if is_real_user(rows[i])), -1)


def calls_by_id(rows: Sequence[Row]) -> dict[str, tuple[str, str]]:
    """`tool_call_id -> (tool name, raw arguments)` over every call in *rows*."""
    found: dict[str, tuple[str, str]] = {}
    for row in rows:
        for call in row.get("tool_calls") or () if row.get("role") == "assistant" else ():
            function = call.get("function") or {}
            found[str(call.get("id") or "")] = (str(function.get("name") or "unknown"),
                                                str(function.get("arguments") or ""))
    return found


def json_object(text: object) -> dict[str, Any]:
    try:
        value = json.loads(text) if isinstance(text, str) and text else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def marker(omitted: int, total: int) -> str:
    return texts()["summarizer"]["marker"].format(omitted=omitted, total=total)


def elide(text: str, limit: int) -> str:
    """At most *limit* characters: the head, then a marker counting what was left out."""
    if len(text) <= limit:
        return text
    total = len(text)
    room = limit - len(marker(total, total))
    if room <= 0:
        return marker(total, total)
    kept = text[:room].rstrip()
    return kept + marker(total - len(kept), total)


def elide_middle(text: str, head: int, tail: int) -> str:
    if len(text) <= head + tail:
        return text
    return text[:head] + marker(len(text) - head - tail, len(text)) + text[len(text) - tail:]
