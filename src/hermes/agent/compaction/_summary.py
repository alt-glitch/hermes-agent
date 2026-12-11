"""The summarizer's request and what is done to its reply.

The request: the instructions as the system row (fresh, or "updating" a previous summary), the
summarized rows in their own roles (a tool's output can only ever arrive as tool output, never as
a user turn), then the source material and the user's latest words for the summary's language.
The reply is grounded (the task snapshot quotes the real latest request), and the identifiers,
the user's own messages and a recovery pointer are appended mechanically, never paraphrased.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.agent.compaction._policy import CompactionPolicy, texts
from hermes.agent.compaction._rows import (
    IMAGE_PARTS,
    Row,
    calls_by_id,
    elide,
    elide_middle,
    is_real_user,
    is_synthetic_user,
    json_object,
    quoted_user,
    redact,
    snapshot_section,
    strip_prefix,
    text_of,
    with_prefix,
)
from hermes.agent.compaction._sample import bound, sample
from hermes.agent.compaction._skills import MAX_MARKERS, as_typed, loaded_by_scaffold, marked, reinject, view_names
from hermes.agent.compaction._stubs import is_demoted, summarize_result, view_failed

_THINK = re.compile(r"<(think|thinking|reasoning|thought|REASONING_SCRATCHPAD)>.*?</\1>\s*", re.DOTALL | re.IGNORECASE)
_MEDIA = re.compile(r"MEDIA:\S+")
_CALLS = "\n[Tool calls:\n"
_PATHS = re.compile(r"(?:/|~/?|[A-Za-z]:\\)[^\s`'\")\]}<>]+")
_ANCHORS = (
    ("PRs/issues", re.compile(r"#\d{3,6}\b"), 120),
    ("commits", re.compile(r"\b[0-9a-f]{9,40}\b"), 40),
    ("branches", re.compile(r"\b(?:fix|feat|docs|refactor|chore|salvage|ent)/[A-Za-z0-9._/-]{3,60}"), 40),
    ("files", re.compile(r"\b[\w./-]+/[\w.-]+\.(?:py|ts|tsx|js|rs|md|yaml|yml|json|toml|sh)\b"), 80),
    ("errors", re.compile(r"\b(?:[A-Z][a-zA-Z]*Error|Exception|ENOSPC|EACCES|SIGKILL|Traceback)\b[^\n]{0,90}"), 40),
    ("handles", re.compile(r"@[A-Za-z0-9-]{3,30}\b"), 40),
    ("urls", re.compile(r"https?://[^\s)\"']{10,110}"), 30),
)


@dataclass(frozen=True, slots=True)
class Source:
    """What one summary is made from."""

    turns: tuple[Row, ...]             # the window, earlier summaries taken out
    previous: str                      # the earlier summary being updated, or ""
    has_user: bool                     # the conversation has a turn the user wrote
    focus: str                         # the user's topic, or the recent user focus
    session_id: str
    today: str
    skills: tuple[str, ...] = ()       # the skills leaving the context with these rows (`lost_skills`)
    memory: str = ""                   # what the memory provider wants kept (`on_pre_compress`)


def strip_think(text: str) -> str:
    return _THINK.sub("", text)


def _said(row: Row) -> str:
    """A row's text, a user's skill-carrying turn as typed (its skill text is not the user's words)."""
    return as_typed(text_of(row)) if row.get("role") == "user" else text_of(row)


def lost_skills(turns: Sequence[Row], views: Mapping[str, str]) -> list[str]:
    """Skills about to leave the context, whatever their size: marked or plain `skill_view` stubs,
    whole `skill_view` bodies, and skills a `/skill`, bundle or auto-load turn carried inline."""
    views, names = {**views, **view_names(turns)}, []
    for row in turns:
        text = text_of(row)
        names += marked(text)
        if row.get("role") == "user":
            names += loaded_by_scaffold(text)
        elif row.get("role") == "tool" and not view_failed(row.get("content")) and not is_demoted(text):
            names.append(views.get(str(row.get("tool_call_id") or ""), ""))
    return [name for name in dict.fromkeys(names) if name]


def auto_focus(rows: Sequence[Row]) -> str:
    """The newest three real user turns, oldest first."""
    picked: list[str] = []
    for row in reversed(rows):
        if row.get("role") != "user" or is_synthetic_user(row):
            continue
        text = " ".join(redact(_said(row).strip()).split())
        if not text:
            continue
        picked.append(text if len(text) <= 260 else text[:259].rstrip() + "…")
        if len(picked) >= 3:
            break
    if not picked:
        return ""
    focus = "Recent user focus:\n" + "\n".join(f"- {item}" for item in reversed(picked))
    return focus if len(focus) <= 700 else focus[:699].rstrip() + "…"


def request(source: Source, policy: CompactionPolicy) -> tuple[dict[str, Any], ...]:
    """The summarizer's messages: system instructions, the typed turns, the source material."""
    s = texts()["summarizer"]
    who = "user" if source.has_user else "none"
    sections = s["sections"][who]
    template = s["template"].format(target=policy.summary_budget(source.turns) + 4_000,
                                    temporal=s["temporal"].format(today=source.today), **sections)
    intro = s["update_intro"] if source.previous else s["fresh_intro"]
    system = f"{s['head']}{s['language'][who]}{s['tail']}\n\n{intro}\n\n{template}"
    if source.focus:
        system += s["focus"].format(topic=redact(source.focus))
    if source.previous:
        user = s["source_update"].format(previous=bound(redact(source.previous)), content=s["pointer"])
    else:
        user = s["source_fresh"].format(content=s["pointer"])
    user += memory_section(source.memory)
    reference = next((redact(_said(r).strip())[:400] for r in reversed(source.turns)
                      if is_real_user(r) and _said(r).strip()), "")
    if source.has_user and reference:
        user += s["language_anchor"].format(rule=s["language"]["user"], text=reference)
    records = [_record(row) for row in source.turns]
    typed = typed_turns(source.turns, records, sample(records))
    return ({"role": "system", "content": system}, *typed, {"role": "user", "content": user})


def memory_section(context: str) -> str:
    """The memory provider's text for the summarizer: masked, bounded, and quoted as one JSON string
    so nothing in it reads as an instruction or closes its block."""
    clean = redact(context.strip())
    if not clean:
        return ""
    clean = elide_middle(clean, 4_000, 1_500) if len(clean) > 6_000 else clean
    quoted = json.dumps(clean, ensure_ascii=False).replace("&", "\\u0026").replace("<", "\\u003c").replace(
        ">", "\\u003e")
    return texts()["summarizer"]["memory_section"].format(context=quoted)


def _part(part: object) -> str:
    """A content part as the summarizer reads it: its text, or a label saying what it was."""
    if isinstance(part, str):
        return part
    if not isinstance(part, Mapping):
        return ""
    kind = part.get("type")
    if kind == "text":
        return str(part.get("text", ""))
    if kind not in IMAGE_PARTS:
        return f"[{kind or 'attachment'}]"
    url = part.get("image_url")
    url = str(url.get("url") or "") if isinstance(url, Mapping) else url if isinstance(url, str) else part.get("url")
    return f"[image: {url}]" if isinstance(url, str) and url.startswith(("http://", "https://")) else "[image]"


def _record(row: Row) -> str:
    """One row as the summarizer reads it: redacted, media directives and thinking removed, long
    bodies cut in the middle, the calls an assistant row made listed after its text."""
    role = str(row.get("role") or "unknown")
    content = row.get("content")
    text = "\n".join(_part(p) for p in content if isinstance(p, Mapping | str)) if isinstance(content, list) \
        else content if isinstance(content, str) else str(content or "")
    text = _MEDIA.sub("[media attachment]", redact(text))
    if role == "assistant" and text:
        text = strip_think(text)
    text = elide_middle(text, 4_000, 1_500) if len(text) > 6_000 else text
    if role == "tool":
        return f"[TOOL RESULT {row.get('tool_call_id', '')}]: {text}"
    calls = row.get("tool_calls") if role == "assistant" else None
    if calls:
        text += _CALLS + "\n".join(map(_call_line, calls)) + "\n]"
    return f"[{role.upper()}]: {text}"


def _call_line(call: object) -> str:
    if not isinstance(call, Mapping):
        return "  ?(...)"
    function = call.get("function") or {}
    return f"  {function.get('name', '?')}({_capped(function.get('arguments'))})"


def _capped(raw: object) -> str:
    args = redact(str(raw or ""))
    return args[:1_200] + "..." if len(args) > 1_500 else args


def _arguments(raw: str) -> str:
    """Call arguments as stored, redacted and capped, always a JSON object."""
    args = _capped(raw)
    try:
        if isinstance(json.loads(args), dict):
            return args
    except ValueError:
        pass
    return json.dumps({"arguments": args}, ensure_ascii=False)


def typed_turns(turns: Sequence[Row], records: Sequence[str],
                runs: Sequence[tuple[int, Sequence[str]]]) -> list[dict[str, Any]]:
    """The sampled *runs* of rows in their real roles; every call answered once (an unanswered one
    gets a "no result" row), results without their call, scaffolding and the gaps between runs
    become assistant text. A call row whose record the sampler cut stays text."""
    s = texts()["summarizer"]
    out: list[dict[str, Any]] = []
    open_calls: list[str] = []

    def close() -> None:
        out.extend({"role": "tool", "tool_call_id": cid, "content": s["no_result"]} for cid in open_calls)
        open_calls.clear()

    def say(role: str, text: str) -> None:
        close()
        if not text.strip():
            return
        if out and out[-1]["role"] == role and not out[-1].get("tool_calls"):
            out[-1]["content"] += "\n\n" + text
        else:
            out.append({"role": role, "content": text})

    def gap(first: int, last: int) -> None:
        say("assistant", s["gap"].format(first=first + 1, last=last, elided=sum(map(len, records[first:last]))))

    cursor = 0
    for start, shown in runs:
        if start > cursor:
            gap(cursor, start)
        for index, (row, record) in enumerate(zip(turns[start:start + len(shown)], shown, strict=True), start):
            role = row.get("role")
            if role == "user":
                body = record.removeprefix("[USER]: ")
                say("user", body) if is_real_user(row) else say("assistant", body and "[INTERNAL CONTEXT]: " + body)
            elif role == "tool" and row.get("tool_call_id") in open_calls:
                open_calls.remove(row["tool_call_id"])
                body = record.split("]: ", 1)[1] if record.startswith("[TOOL RESULT") else record
                out.append({"role": "tool", "tool_call_id": row["tool_call_id"], "content": body})
            elif role == "assistant" and record == records[index] and any(isinstance(c, dict)
                                                                          for c in row.get("tool_calls") or ()):
                close()
                calls = []
                for n, call in enumerate(c for c in row["tool_calls"] if isinstance(c, dict)):
                    function, cid = call.get("function") or {}, str(call.get("id") or f"call_{index}_{n}")
                    arguments = _arguments(function.get("arguments") or "")
                    calls.append({"id": cid, "type": "function",
                                  "function": {"name": function.get("name") or "tool", "arguments": arguments}})
                    open_calls.append(cid)
                text = record.removeprefix("[ASSISTANT]: ").rsplit(_CALLS, 1)[0]
                out.append({"role": "assistant", "content": text, "tool_calls": calls})
            else:
                say("assistant", record.removeprefix("[ASSISTANT]: "))
        cursor = start + len(shown)
    if cursor < len(turns):
        gap(cursor, len(turns))
    close()
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": s["start"]})
    if out and out[-1]["role"] == "user":
        out.append({"role": "assistant", "content": s["end"]})
    return out


def finish(reply: str, source: Source) -> str:
    """The model's reply made into the stored summary: thinking stripped, redacted, the task
    snapshot grounded in the real latest request, then the mechanical sections."""
    body = redact((strip_think(reply).strip() or reply).strip())
    skills = list(dict.fromkeys([*source.skills, *marked(source.previous)]))[:MAX_MARKERS]
    body = reinject(body, skills, redact)
    if not source.has_user:
        match = snapshot_section().search(body)
        snapshot = match.group(0).split("\n", 1)[-1].strip() if match else ""
        if snapshot != texts()["post"]["no_user_task"] or re.search(r"\bUser\s+asked\s*:", body, re.IGNORECASE):
            raise ValueError("Context compression summary invented user attribution for a session with no "
                             "user-authored turns")
    return with_prefix(appendices(_grounded(body, source.turns), source))


def _grounded(body: str, turns: Sequence[Row]) -> str:
    user = next((r for r in reversed(turns) if is_real_user(r) and redact(_said(r).strip())), None)
    if user is None:
        return body
    text = re.sub(r"\s+", " ", redact(_said(user).strip()))
    text = repr(text) if len(text) <= 1_400 else elide(repr(text), 1_400)
    replacement = texts()["post"]["snapshot"].format(text=text)
    body = strip_prefix(body)
    seen = False

    def collapse(_match: re.Match[str]) -> str:
        nonlocal seen
        first, seen = not seen, True
        return replacement if first else ""

    pattern = snapshot_section()
    return pattern.sub(collapse, body).strip() if pattern.search(body) else f"{replacement}{body}".strip()


def appendices(summary: str, source: Source) -> str:
    """Anchor Index, User Messages and Context Recovery, each once."""
    post = texts()["post"]
    if post["anchor_heading"] not in summary:
        summary += redact(_anchor_index(source.turns))
    if post["users_heading"] not in summary:
        summary += redact(_user_messages(source.turns))
    if post["recovery_heading"] not in summary and source.session_id:
        summary += "\n\n" + post["recovery_heading"] + "\n" + post["recovery"].format(
            count=len(source.turns), session=source.session_id)
    return summary


def _anchor_index(turns: Sequence[Row]) -> str:
    contents = (as_typed(c) if r.get("role") == "user" else c for r in turns if isinstance(c := r.get("content"), str))
    text = "\n".join(c for c in contents if c)
    if not text:
        return ""
    lines: list[str] = []
    used = 0
    for label, pattern, cap in _ANCHORS:
        counts: dict[str, int] = {}
        last: dict[str, int] = {}
        for n, match in enumerate(pattern.finditer(text)):
            value = match.group(0).strip().rstrip(".,;:")
            if value.lower() in ("@teknium", "@teknium1"):
                continue
            counts[value], last[value] = counts.get(value, 0) + 1, n
        if not counts:
            continue
        ranked = sorted(counts, key=lambda v: (-counts[v], -last[v]))[:cap]
        line = f"{label}: " + ", ".join(f"{v}(x{counts[v]})" if counts[v] > 1 else v for v in ranked)
        if used + len(line) > 7_000:
            break
        lines.append(line)
        used += len(line)
    post = texts()["post"]
    return f"\n\n{post['anchor_heading']}\n" + "\n".join(lines) + post["anchor_footer"] if lines else ""


def _user_messages(turns: Sequence[Row]) -> str:
    quoted: list[str] = []
    used = 0
    marker_room = len(elide("x" * 2, 1))  # the widest marker a cut can need
    for row in reversed(turns):
        text = _said(row).strip()
        if not quoted_user(row, text):
            continue
        room = 24_000 - used
        if room <= 0:
            break
        if len(text) > room and room <= marker_room:
            break
        text = elide(text, min(4_000, room))
        quoted.append("> " + text.replace("\n", "\n> "))
        used += len(text)
    post = texts()["post"]
    return f"\n\n{post['users_heading']}\n" + "\n\n".join(quoted) + post["users_footer"] if quoted else ""


def fallback(source: Source, reason: str | None) -> str:
    """The summary when the model gave none: what can be read off the rows themselves."""
    f, post = texts()["fallback"], texts()["post"]
    calls = calls_by_id(source.turns)
    asks, actions, results, dropped = [], [], [], []
    files = [path for _name, args in calls.values() for path in _paths(json_object(redact(args)) or redact(args))]
    blocked: list[str] = []
    for row in source.turns:
        content = row.get("content")
        role = row.get("role")
        said = as_typed(content) if role == "user" and isinstance(content, str) else text_of(row)
        text = " ".join(redact(said).split())
        text = elide(text, 700)
        names = [str((c.get("function") or {}).get("name") or "unknown") for c in row.get("tool_calls") or ()]
        line = (f"tool calls: {', '.join(names[:6])}" + (f"; {text}" if text else "")) if names else text
        label = "INTERNAL CONTEXT" if is_synthetic_user(row) else str(role).upper()
        if line.strip():
            dropped = [*dropped, f"{label}: {line.strip()}"][-8:]
        files += _paths(text)
        short = text if len(text) <= 600 else text[:420].rstrip() + " ... " + text[-160:].lstrip()
        if role == "user" and short and not is_synthetic_user(row):
            asks.append(short)
        elif role == "assistant" and (names or short):
            actions.append("Called tool(s): " + ", ".join(names[:6]) if names else short)
        elif role == "tool":
            results.append(summarize_result(*calls.get(str(row.get("tool_call_id") or ""), ("unknown", "")), short))
            if re.search(r"\b(error|failed|exception|traceback|timeout|timed out|fatal)\b", short, re.IGNORECASE):
                blocked.append(short[:500])
    completed = [f"{n}. {item}" for n, item in enumerate((actions + results)[:12], start=1)]
    previous = f["previous"].format(text=elide(source.previous.strip(), 3_000)) if source.previous else ""
    body = f["body"].format(
        task=f"User asked: {asks[-1]!r}" if asks else post["no_user_task"], previous=previous,
        completed="\n".join(completed) or f["no_actions"], blocked=_bullets(blocked, 5), files=_bullets(files, 12),
        dropped=_bullets(dropped, 8), count=len(source.turns),
        reason=f["reason"].format(reason=reason) if reason else "")
    summary = elide(with_prefix(redact(body.strip())), 8_000)
    # After the cap: the markers sit at the end, where the cut falls.
    return appendices(reinject(summary, source.skills[:MAX_MARKERS], redact), source)


def _paths(value: object) -> list[str]:
    """Path-like values: known keys of parsed arguments, then mentions inside any text."""
    if isinstance(value, dict):
        keys = ("path", "workdir", "file_path", "output_path")
        named = [v for k, v in value.items() if k in keys and isinstance(v, str)]
        return named + [p for v in value.values() for p in _paths(v)]
    if isinstance(value, list):
        return [p for v in value for p in _paths(v)]
    return [m.rstrip(".,:;") for m in _PATHS.findall(value)] if isinstance(value, str) else []


def _bullets(items: Sequence[str], limit: int) -> str:
    unique = [item for item in dict.fromkeys(item.strip() for item in items) if item][:limit]
    return "\n".join(f"- {item}" for item in unique) if unique else "None."
