"""A user row that carries a `/skill` invocation or a channel's auto-loaded skill, shown as typed.

`main` stores the turn the model saw: the activation note, the whole skill body, then what the user
typed. Listings show it the way the user typed it (`/work — fix the title`, or `/work` alone), from
the same excerpt `main` reads: the row with line ends as spaces, and when it is longer than two
windows, its head and tail joined by `EXCERPT_JOINT`. The markers below are `main`'s text.
"""

import re
import sqlite3
from dataclasses import dataclass

from hermes.core.ids import SessionId

INVOKED = "[IMPORTANT: The user has invoked the "
AUTO_LOADED = '[IMPORTANT: The "'
EXCERPT_JOINT = "\x1e"
WINDOW = 400

_SINGLE_END = "The full skill content is loaded below.]"
_SINGLE_INSTRUCTION = "The user has provided the following instruction alongside the skill invocation: "
_RUNTIME_NOTE = "\n\n[Runtime note:"
_BUNDLE = " skill bundle,"
_BUNDLE_INSTRUCTION = "\nUser instruction: "
_BUNDLE_FIRST = "\n\n[Loaded as part of the "
_NAME = re.compile(re.escape(INVOKED) + r'"([^"]*)"')
_AUTO_NAME = re.compile(re.escape(AUTO_LOADED) + r'([^"]*)"')
_DIR_NOTE_END = "then run them with the terminal tool using the absolute path."
_TRAILING = (("[Skill config (", "\n]"), ("[Skill setup note: ", "]\n\n"),
             ("[This skill has supporting files", "/scripts/foo.js`)."))


def scaffolded(content: str) -> bool:
    """Either note opens the row (compared as SQL's LIKE does: ASCII case folded)."""
    head = content[:len(INVOKED)].lower()
    return head.startswith(INVOKED.lower()) or head.startswith(AUTO_LOADED.lower())


def excerpt(content: str) -> str:
    flat = content.replace("\n", " ").replace("\r", " ")
    if len(content) > 2 * WINDOW:
        return flat[:WINDOW] + EXCERPT_JOINT + flat[-WINDOW:]
    return flat[:2 * WINDOW]


def describe(text: str) -> str | None:
    """`/name — instruction`, `/name` for a bare invocation, the typed text after an auto-load, or None
    when *text* carries neither note."""
    if text.startswith(AUTO_LOADED):
        found = _AUTO_NAME.match(text)
        name = found.group(1) if found else ""
        tail = _auto_typed(text)
        if not tail:
            return f"/{name}" if name else None
        return " ".join(tail.split())
    if not text.startswith(INVOKED):
        return None
    found = _NAME.match(text)
    name = (found.group(1) if found else "").strip()
    label = name if name.startswith("/") else f"/{name}"
    instruction = _instruction(text)
    if instruction:
        instruction = " ".join(instruction.split(EXCERPT_JOINT)[0].split())
        if instruction:
            return f"{label} — {instruction}" if name else instruction
    return label if name else None


def _instruction(text: str) -> str | None:
    """A bundle names the instruction before the skills (first marker); a single skill after its body,
    which may quote the marker (last one)."""
    if _BUNDLE in text:
        at, marker, stop = text.find(_BUNDLE_INSTRUCTION), _BUNDLE_INSTRUCTION, _BUNDLE_FIRST
    elif _SINGLE_END in text:
        at, marker, stop = text.rfind(_SINGLE_INSTRUCTION), _SINGLE_INSTRUCTION, _RUNTIME_NOTE
    else:
        return None
    if at < 0:
        return None
    return text[at + len(marker):].split(stop, 1)[0].strip() or None


def _auto_typed(text: str) -> str:
    """What follows the last auto-loaded skill's closing note (and the note blocks after it)."""
    end = text.rfind(_DIR_NOTE_END)
    if end == -1:
        return ""
    tail = text[end + len(_DIR_NOTE_END):].lstrip()
    while close := next((c for start, c in _TRAILING if tail.startswith(start)), None):
        cut = tail.find(close)
        tail = tail[cut + len(close):].lstrip() if cut >= 0 else ""
    return tail.strip()


@dataclass(frozen=True, slots=True)
class Scaffolded:
    """A titled session whose first user row is a `/skill` invocation or an auto-load: its title was made from
    the skill's body, not the request."""
    session_id: SessionId
    title: str
    content: str


def scaffolded_sessions(conn: sqlite3.Connection, limit: int) -> list[Scaffolded]:
    """`main`'s `list_skill_scaffolded_sessions`: newest started first, at most *limit*."""
    rows = conn.execute(
        "SELECT s.id, s.title, m.content FROM sessions s JOIN messages m ON m.id = ("
        " SELECT m2.id FROM messages m2 WHERE m2.session_id = s.id AND m2.role = 'user' AND m2.content IS NOT NULL"
        " ORDER BY m2.timestamp, m2.id LIMIT 1)"
        " WHERE s.title IS NOT NULL AND (m.content LIKE ? OR m.content LIKE ?) ORDER BY s.started_at DESC LIMIT ?",
        (INVOKED + "%", AUTO_LOADED + "%", int(limit))).fetchall()
    return [Scaffolded(SessionId(str(i)), str(title), str(content)) for i, title, content in rows]
