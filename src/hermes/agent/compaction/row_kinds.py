"""What a transcript row is, as compaction sees it: an `Entry` pairs the wire row (what is priced and
sent, the roles a strict template counts, the call a tool row answers) with the row's typed message
(what it is: a real user turn or scaffolding, a summary carrier, a stub). Nothing here reads Hermes'
own text back: a carrier is a row whose message holds a `Summary`, a shortened result one whose body is
a `Stub` (a row stored without parts was read into the same values once, at the store's boundary).
Plus the elision marker and the redaction every text crossing into a summary goes through."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

from hermes.agent.compaction.policy import texts
from hermes.agent.conversation import legacy
from hermes.agent.conversation import rows as stored
from hermes.agent.conversation import wire as serializer
from hermes.agent.conversation.parts import (
    AssistantMessage,
    Call,
    Earlier,
    Layout,
    Message,
    Part,
    Restated,
    Said,
    Stub,
    Summary,
    ToolResult,
    UserMessage,
    stub_of,
    summary_of,
)
from hermes.agent.notices import Kind
from hermes.core.redact import Mode, Redactor

Row = Mapping[str, Any]
IMAGE_PARTS = frozenset({"image", "image_url", "input_image"})


@dataclass(frozen=True, slots=True)
class Entry:
    """One row: *row* as the model is sent it, *message* what it is."""

    row: Mapping[str, Any]
    message: Message
    uid: str | None = None  # Only a newly synthesized row needs a new identity.

    @property
    def role(self) -> str:
        return str(self.row.get("role") or "")

    @property
    def content(self) -> Any:
        return self.row.get("content")

    @property
    def calls(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(c for c in self.row.get("tool_calls") or () if isinstance(c, Mapping))

    @property
    def call_id(self) -> str:
        return str(self.row.get("tool_call_id") or "")

    @property
    def summary(self) -> Summary | None:
        return summary_of(self.message)

    @property
    def stub(self) -> Stub | None:
        return stub_of(self.message)

    def shortened(self, stub: Stub) -> Entry:
        """This tool row shortened to *stub*."""
        assert isinstance(self.message, ToolResult)
        content = stub.content if isinstance(stub.content, str) else [dict(p) for p in stub.content]
        result = ToolResult(self.message.call, self.message.name, stub, self.message.state)
        return self.with_row({**self.row, "content": content}, result)

    def with_row(self, row: Mapping[str, Any], message: Message | None = None) -> Entry:
        return Entry(row, self.message if message is None else message, self.uid)


def entries(rows: Sequence[Row], messages: Sequence[Message], uids: Sequence[str]) -> list[Entry]:
    return [Entry(row, message, uid) for row, message, uid in zip(rows, messages, uids, strict=True)]


def read(rows: Sequence[Row]) -> list[Entry]:
    """Rows nothing typed (a caller's own, a test's) as entries, each read once as the store's boundary
    reads a row stored without parts."""
    names: dict[str, str] = {}
    out: list[Entry] = []
    for row in rows:
        content = row.get("content")
        message: Message
        if row.get("role") == "user":
            message = legacy.decode(content if isinstance(content, str) else "")
        elif row.get("role") == "tool":
            message = stored.result_of(row, names.get(str(row.get("tool_call_id") or ""), ""))
        else:
            message = stored.reply_of(row)
            names.update((c.id, c.name) for c in message.calls)
        out.append(Entry(row, message))
    return out


def rows_of(rows: Sequence[Entry]) -> list[dict[str, Any]]:
    return [dict(e.row) for e in rows]


@cache
def _redactor() -> Redactor:
    return Redactor()


def redact(text: str) -> str:
    """Strict: text that crosses into a summary persists and re-enters every later prompt."""
    return str(_redactor().redact(text, Mode(force=True, urls=True))) if text else ""


def as_written(entry: Entry) -> Entry:
    """*entry* without the recalled memory fenced onto a user's message (what the user wrote)."""
    message = entry.message
    if not isinstance(message, UserMessage) or not isinstance(entry.content, str):
        return entry
    clean = serializer.sent(message.without_recall())
    clean = clean if isinstance(clean, str) else entry.content
    return entry if clean.rstrip() == entry.content.rstrip() else entry.with_row({**entry.row, "content": clean})


def text_of(row: Row | Entry) -> str:
    content = row.content if isinstance(row, Entry) else row.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") for p in content if isinstance(p, Mapping))
    return ""


def is_carrier(entry: Entry) -> bool:
    """A row that holds a compaction summary, standalone or merged into a kept row."""
    return entry.summary is not None


def prior_content(entry: Entry) -> Entry | None:
    """A carrier without its summary: the kept row's own text, or None when it held only the summary."""
    summary = entry.summary
    if summary is None:
        return entry
    if summary.raw is None and summary.restated and summary.layout is not Layout.MERGED:
        # As `main` reads its own carrier: what follows the end line is a kept row (the restated request,
        # then the row the summary sat ahead of).
        text = serializer.restated(summary.restated) + (f"\n\n{summary.prior}" if summary.prior else "")
        prior: tuple[Part, ...] = (Earlier(summary.prior, summary.prior, summary.prior_kind, True, summary.prior),) \
            if summary.prior else ()
        return Entry({**entry.row, "content": text}, UserMessage((Restated(summary.restated), *prior)))
    if not summary.prior:
        return None
    message: Message
    if isinstance(entry.message, AssistantMessage):
        message = AssistantMessage((Said(summary.prior), *(p for p in entry.message.parts if isinstance(p, Call))))
    else:
        typed = summary.prior_kind is None or summary.prior_kind is Kind.REDIRECT
        message = UserMessage((Earlier(summary.prior, summary.prior, summary.prior_kind, typed, summary.prior),))
    return Entry({**entry.row, "content": summary.prior}, message)


def is_synthetic_user(entry: Entry) -> bool:
    """Scaffolding in a user row: a summary, a nudge, a notice; never the user's own words."""
    if not isinstance(entry.message, UserMessage):
        return False
    if is_carrier(entry):
        return True
    text, synthetic = text_of(entry).strip(), texts()["synthetic"]
    return text in synthetic["texts"] or text.startswith(tuple(synthetic["prefixes"])) or not _typed(entry.message)


def _typed(message: UserMessage) -> bool:
    """The person's words (or a redirect's context ahead of them), not a notice of Hermes'."""
    kind = message.kind
    return kind is None or kind is Kind.REDIRECT


def is_real_user(entry: Entry) -> bool:
    return entry.role == "user" and bool(text_of(entry).strip()) and not is_synthetic_user(entry)


def quoted_user(entry: Entry, text: str) -> bool:
    """A real user row whose words (*text*, as typed) are quoted back verbatim (notices and steers are not)."""
    return is_real_user(entry) and bool(text.strip()) and isinstance(entry.message, UserMessage) and \
        _typed(entry.message) and not text.lstrip().startswith(tuple(texts()["synthetic"]["quoted_prefixes"]))


def is_steer(entry: Entry) -> bool:
    return isinstance(entry.message, UserMessage) and entry.message.kind is Kind.STEER


def visible_role(entry: Entry) -> str | None:
    """The role a strict alternation template counts; tool rows and call rows do not count."""
    role = entry.role
    return None if role == "tool" or (role == "assistant" and entry.calls) else role


def last_real_user(rows: Sequence[Entry], start: int = 0) -> int:
    return next((i for i in range(len(rows) - 1, start - 1, -1) if is_real_user(rows[i])), -1)


def calls_by_id(rows: Sequence[Entry]) -> dict[str, tuple[str, str]]:
    """`tool_call_id -> (tool name, raw arguments)` over every call in *rows*."""
    found: dict[str, tuple[str, str]] = {}
    for entry in rows:
        for call in entry.calls if entry.role == "assistant" else ():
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
