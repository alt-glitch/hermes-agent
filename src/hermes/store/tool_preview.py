"""Previews of long tool outputs: what a transcript page sends instead of a stored tool result (`main`'s HADESK-352).

A client that asks for previews (`tool_preview_chars`) gets a long generic tool output cut to that many characters,
with the stored length beside it, and reads the row whole when the person asks for it. `main` decides in SQL
(persistence/sqlite/conversation/_store/tool_preview.py); this is the same decision over a row already read, with
the two looks at the row's turn asked of the same file:

- a result a structured card reads (diffs, clarify answers, todos, pictures, delegation, connectors, ...) stays whole,
  and so does one without a tool name (a legacy row may be such a card, `main` cc4a603d89);
- a result that names media (`MEDIA:`) stays whole, and so does a non-generic plugin result whose turn's assistant
  reply names media, so the reply finds the call that made it (`main` d4a4fa996a: looked up by the turn, never by a
  distance in row ids, which other chats' rows interleave);
- the agent-delivery command's own terminal result stays whole, and only its own: a terminal call issued beside it
  is cut as usual (`main` e804151c38);
- a known JSON envelope (terminal, read_file, search) keeps its status fields and cuts its text bodies; any other
  output is cut as text (`main` 42c5b3d389: one table, spaces-only left trim as SQLite's `ltrim`).
"""

import json
import sqlite3
from dataclasses import dataclass
from typing import Final

from hermes.core.ids import SessionId
from hermes.core.units import ByteCount

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None

MAX_PREVIEW: Final = 65536
"""The longest preview a client may ask for (`main`'s `tool_preview_chars` bound)."""

STRUCTURED_PREFIX: Final = "\x00json:"

WHOLE_CARD_TOOLS: Final = frozenset({
    "edit_file", "patch", "write_file", "clarify", "todo", "todo_list", "image_generate", "delegate_task",
    "manage_connections", "setup_mcp", "manage_catalog", "set_theme", "setup_beat", "tool_call", "message_agent",
    "text_to_speech", "browser_take_screenshot", "vision_analyze", "web_search"})
GENERIC_TOOLS: Final = frozenset({
    "terminal", "execute_code", "read_file", "search_files", "list_files", "web_extract", "browser_exec",
    "browser_snapshot", "skill_view", "session_search"})
ENVELOPES: Final = (
    (("terminal", "execute_code"), ("output", "stdout", "stderr"),
     ("exit_code", "success", "ok", "status", "duration_s", "duration_seconds")),
    (("read_file",), ("content",), ("total_lines", "file_size", "path", "truncated", "next_offset", "is_binary")),
    (("search_files", "browser_snapshot"), ("matches_text", "snapshot"), ("total_count", "count", "truncated", "url",
                                                                          "title")),
)

# The agent-delivery command (`hermes -p <profile> chat -q "Message from ..."`) as `main` matches it.
_DELIVERY: Final = "%-p %chat%-q%Message from%"


@dataclass(frozen=True, slots=True)
class Cut:
    """A preview cut the content: the stored content's length."""

    chars: int
    bytes: ByteCount


@dataclass(frozen=True, slots=True)
class Preview:
    text: str
    cut: Cut


@dataclass(frozen=True, slots=True)
class ToolRow:
    """What the decision reads of one stored `tool` row: where it is and what it holds, as stored."""

    rowid: int
    session: SessionId
    tool_name: str                 # "" when the row names none
    tool_call_id: str | None
    raw: str | None


def preview(conn: sqlite3.Connection, row: ToolRow, limit: int) -> Preview | None:
    """The preview a page sends for *row*, or None when the row goes whole."""
    raw, tool = row.raw, row.tool_name
    if raw is None or len(raw) <= limit or raw.startswith(STRUCTURED_PREFIX) or "MEDIA:" in raw:
        return None
    if not tool or tool in WHOLE_CARD_TOOLS:
        return None
    if tool == "terminal" and row.tool_call_id is not None and _delivers(conn, row):
        return None
    if tool not in GENERIC_TOOLS and _media_reply_in_turn(conn, row):
        return None
    return Preview(cut(raw, tool, limit), Cut(len(raw), ByteCount(len(raw.encode()))))


def _variants(expr: str) -> str:
    """SQL for an id and, when it is a bridged `call_id|item_id`, each half (NULL otherwise)."""
    bar = f"instr({expr}, '|')"
    return (f"{expr}, CASE WHEN {bar} > 0 THEN substr({expr}, 1, {bar} - 1) END,"
            f" CASE WHEN {bar} > 0 THEN substr({expr}, {bar} + 1) END")


# The call that issued a result: their pairing ids meet (a call's call_id, id or response_item_id, the result's
# tool_call_id, both halves of a bridged id on either side). The whole-array LIKE keeps json_each off other rows.
_ISSUED_BY_DELIVERY: Final = (
    "WITH a(calls, result) AS (SELECT ?, ?) SELECT CASE WHEN a.calls LIKE '{like}' AND json_valid(a.calls) THEN"
    " EXISTS (SELECT 1 FROM json_each(a.calls) AS c WHERE EXISTS ("
    "SELECT 1 FROM json_each(json_array({calls})) AS cv JOIN json_each(json_array({result})) AS rv"
    " ON cv.value = rv.value WHERE cv.value <> '') AND c.value LIKE '{like}') ELSE 0 END FROM a").format(
    like=_DELIVERY, result=_variants("a.result"),
    calls=", ".join(_variants(f"json_extract(a.calls, c.fullkey || '.{key}')")
                    for key in ("call_id", "id", "response_item_id")))


def _delivers(conn: sqlite3.Connection, row: ToolRow) -> bool:
    """The call that issued this result, on its session's nearest earlier assistant row, is the delivery command."""
    found = conn.execute(
        "SELECT tool_calls FROM messages WHERE session_id = ? AND id < ? AND role = 'assistant'"
        " ORDER BY id DESC LIMIT 1", (row.session, row.rowid)).fetchone()
    if found is None or not isinstance(found[0], str):
        return False
    return bool(conn.execute(_ISSUED_BY_DELIVERY, (found[0], row.tool_call_id)).fetchone()[0])


def _media_reply_in_turn(conn: sqlite3.Connection, row: ToolRow) -> bool:
    """An assistant reply after this result and before the session's next user row names media."""
    return conn.execute(
        "SELECT 1 FROM messages WHERE session_id = ? AND id > ? AND id < COALESCE((SELECT id FROM messages"
        " WHERE session_id = ? AND id > ? AND role = 'user' ORDER BY id LIMIT 1), 9223372036854775807)"
        " AND role = 'assistant' AND content IS NOT NULL AND instr(content, 'MEDIA:') > 0 LIMIT 1",
        (row.session, row.rowid, row.session, row.rowid)).fetchone() is not None


def cut(raw: str, tool_name: str, limit: int) -> str:
    """A long tool output cut to *limit*: a known JSON envelope keeps its status fields and cuts its bodies."""
    family = next((family for family in ENVELOPES if tool_name in family[0]), None)
    if family is None or not raw.lstrip(" ").startswith("{"):
        return raw[:limit]
    try:
        value = json.loads(raw)
    except ValueError:
        return raw[:limit]
    _names, bodies, scalars = family
    if not isinstance(value, dict) or not any(isinstance(value.get(key), str) for key in bodies):
        return raw[:limit]
    texts = [key for key in bodies if isinstance(value.get(key), str)]
    out: dict[str, Json] = {}
    for key in bodies:
        if isinstance(body := value.get(key), str):
            share = max(limit // 2, 1) if key in ("stdout", "stderr") and set(texts) >= {"stdout", "stderr"} else limit
            out[key] = body[:share]
    for key, cap in (("error", limit), *((name, 256) for name in scalars)):
        match value.get(key):
            case str() as text:
                out[key] = text[:cap]
            case bool() | int() | float() as scalar:
                out[key] = scalar
            case _:
                pass
    return json.dumps(out, separators=(",", ":"), ensure_ascii=False)
