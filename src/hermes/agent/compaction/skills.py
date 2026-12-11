"""Skills through a compaction. A skill's instructions live in its `skill_view` result or in the
`/skill` turn that carried them inline; once compaction shortens or summarizes that row, the model
would still believe the skill is loaded. So every skill about to be lost leaves a
`[SKILL_PRUNED: ...]` marker naming how to reload it, the summary carries the markers again even
when the summarizer paraphrased them away, and the summary row then states the rule for reacting
to them, once. A skill loaded just now (or named by the user in the kept tail) keeps its body.
A `/skill` turn is quoted as the user typed it, never as the skill text it expanded to.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from functools import cache
from typing import Any

from hermes.agent.compaction.policy import texts
from hermes.agent.compaction.row_kinds import Row, json_object, text_of

MARKER_PREFIX = "[SKILL_PRUNED:"
MAX_MARKERS = 20                       # the newest skills a summary re-states
_RECENT = 10                           # rows in which a skill_view counts as just loaded


def marker(name: str) -> str:
    return texts()["skills"]["marker"].format(name=name)


@cache
def _marker_pattern() -> re.Pattern[str]:
    return re.compile(re.escape(MARKER_PREFIX) + r"[^\]]*?reload with skill_view\(name='([^']+)'\)")


def marked(text: str) -> list[str]:
    """The skills *text*'s markers name, in order, once each."""
    return list(dict.fromkeys(m.group(1) for m in _marker_pattern().finditer(text or "")))


def rule() -> str:
    return texts()["skills"]["rule"]


def without_rule(content: str) -> str:
    return content.replace(f"\n\n{rule()}", "")


def reinject(summary: str, names: Sequence[str], redact: Any) -> str:
    """The markers the summary lacks, appended under their own heading."""
    missing = [marker(name) for name in names if marker(name) not in summary]
    if not missing:
        return summary
    return summary + redact("\n\n" + texts()["skills"]["heading"] + "\n" + "\n".join(missing))


def with_rule(summary: str, head: list[dict[str, Any]], tail: list[dict[str, Any]]) -> tuple[
        str, list[dict[str, Any]], list[dict[str, Any]]]:
    """The rule once, on the summary, when any kept text holds a marker; a kept row's own copy of it
    moves onto the summary."""
    def unruled(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{**row, "content": without_rule(row["content"])} if row.get("role") != "system"
                and isinstance(row.get("content"), str) and rule() in row["content"] else row for row in rows]

    head, tail = unruled(head), unruled(tail)
    found = (summary, *(text_of(row) for row in (*head, *tail)))
    if any(rule() in text for text in found) or not any(MARKER_PREFIX in text for text in found):
        return summary, head, tail
    return f"{summary}\n\n{rule()}", head, tail


def view_names(rows: Sequence[Row]) -> dict[str, str]:
    """`tool_call_id -> skill name` for every `skill_view` call."""
    found: dict[str, str] = {}
    for _index, call_id, name in _views(rows):
        found[call_id] = name
    return found


def _views(rows: Sequence[Row]) -> list[tuple[int, str, str]]:
    out: list[tuple[int, str, str]] = []
    for index, row in enumerate(rows):
        for call in row.get("tool_calls") or () if row.get("role") == "assistant" else ():
            function = call.get("function") or {} if isinstance(call, Mapping) else {}
            arguments = function.get("arguments")
            if function.get("name") != "skill_view" or not isinstance(arguments, str):
                continue
            if isinstance(name := json_object(arguments).get("name"), str) and name:
                out.append((index, str(call.get("id") or ""), name))
    return out


def protected(rows: Sequence[Row], boundary: int) -> set[str]:
    """Skills (lower-cased) whose `skill_view` bodies stay whole: loaded in the newest rows or inside
    the kept tail, or named by a user row there."""
    if not rows:
        return set()
    first = min(max(0, len(rows) - _RECENT), max(0, boundary))
    said = [row["content"].lower() for row in rows[max(0, boundary):]
            if row.get("role") == "user" and isinstance(row.get("content"), str) and row["content"]]
    return {name.lower() for index, _call, name in _views(rows)
            if index >= first or any(name.lower() in text for text in said)}


def is_protected(tool: str, arguments: str, names: set[str] | None) -> bool:
    if not names or tool != "skill_view":
        return False
    name = json_object(arguments).get("name", "")
    return isinstance(name, str) and bool(name) and name.lower() in names


def loaded_by_scaffold(content: object) -> list[str]:
    """The skills a `/skill`, bundle or auto-load turn carried inline; [] for any other text. Only a
    complete activation header counts."""
    s = texts()["skills"]
    if not isinstance(content, str):
        return []
    if content.startswith(s["auto_prefix"]):
        header = _auto_header()
        return [m.group(1) for m in header.finditer(content)] if header.match(content) else []
    if not content.startswith(s["invoked"]):
        return []
    first = content.split("\n", 1)[0]
    if s["bundle"] in first:
        loaded = re.search(rf"^{re.escape(s['bundle_loaded'])}(.+)$", content, re.MULTILINE)
        return [n.strip() for n in loaded.group(1).split(",") if n.strip()] if loaded else []
    name = _invoked_name(content)
    return [name] if first.endswith(s["single_end"]) and name else []


def as_typed(content: str) -> str:
    """A skill-carrying turn as the user typed it (`/work fix the leak`); any other text unchanged."""
    if not loaded_by_scaffold(content):
        return content
    s = texts()["skills"]
    if content.startswith(s["auto_prefix"]):
        name = m.group(1) if (m := re.match(re.escape(s["auto_prefix"]) + r'([^"]*)"', content)) else ""
        typed = _auto_typed(content)
        return " ".join(typed.split()) if typed else f"/{name}" if name else ""
    name = (_invoked_name(content) or "").strip()
    label = name if name.startswith("/") else f"/{name}"
    instruction = _instruction(content)
    if instruction:
        instruction = " ".join(instruction.split(s["excerpt_joint"])[0].split())
        if instruction:
            return f"{label} {instruction}" if name else instruction
    return label if name else ""


@cache
def _auto_header() -> re.Pattern[str]:
    s = texts()["skills"]
    return re.compile(re.escape(s["auto_prefix"]) + r'([^"]*)' + re.escape(s["auto_suffix"]))


def _invoked_name(content: str) -> str | None:
    m = re.match(re.escape(texts()["skills"]["invoked"]) + r'"([^"]*)"', content)
    return m.group(1) if m else None


def _instruction(content: str) -> str | None:
    """The instruction the user typed beside the skill: a bundle puts it before the loaded skills
    (first marker), a single skill after its body (last marker: the body may quote the marker)."""
    s = texts()["skills"]
    if s["bundle"] in content:
        at, marker_text, stop = content.find(s["bundle_instruction"]), s["bundle_instruction"], s["bundle_first"]
    elif s["single_end"] in content:
        at, marker_text, stop = content.rfind(s["instruction"]), s["instruction"], s["runtime_note"]
    else:
        return None
    return content[at + len(marker_text):].split(stop, 1)[0].strip() or None if at >= 0 else None


def _auto_typed(content: str) -> str:
    """The user's text after the last auto-loaded skill's footer (and any trailing note blocks)."""
    s = texts()["skills"]
    end = content.rfind(s["dir_note_end"])
    if end == -1:
        return ""
    tail = content[end + len(s["dir_note_end"]):].lstrip()
    while block := next((close for start, close in s["trailing"] if tail.startswith(start)), None):
        cut = tail.find(block)
        tail = tail[cut + len(block):].lstrip() if cut >= 0 else ""
    return tail.strip()
