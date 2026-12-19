"""`/save`: one conversation written to a file as the JSON export record, a Markdown transcript or a standalone
HTML page, in `main`'s formats (hermes_cli/session_export.py `render_session_for_save` and its markdown,
session_export_html.py `generate_html_export`; the page's styles, script and icons are `page.html` and
`icons.json`, as `main` ships them). Every surface parses the same words (`parse`) and renders the same bytes
(`render`); where the file goes is the surface's.
"""

import json
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from importlib import resources

from hermes.core.redact import Mode, Redactor
from hermes.store.session_export import Record, epoch, timings

# A record as read back: the store's export record, or any mapping shaped like one.
type Saved = Mapping[str, object]

USAGE = """/save — export the current session to a file
Usage: /save <format> [filename] [redact]

Formats:
  json    full session snapshot (canonical export shape)
  md      readable Markdown transcript
  html    standalone single-file HTML page (shareable, no dependencies)

Options:
  filename   optional output name/path (default: auto-named;
             CLI saves under ~/.hermes/sessions/saved/)
  redact     scrub API keys, tokens, and credentials before writing

Examples:
  /save json
  /save html
  /save md notes.md
  /save html session.html redact"""

_FORMATS = {"json": "json", "snapshot": "json", "md": "md", "markdown": "md", "html": "html"}


@dataclass(frozen=True, slots=True)
class Request:
    """`/save <format> [filename] [redact]`: *format* is json, md or html; *filename* as typed, if any."""

    format: str
    filename: str | None
    redact: bool


@dataclass(frozen=True, slots=True)
class Refused:
    """Words that are not a save: what to print (the usage, after the reason when there is one)."""

    reason: str | None


def parse(args: str, *, default_format: str | None = None) -> Request | Refused:
    """`main`'s reading of `/save`'s words: a trailing `redact` (`-redact`, `--redact`), then the format, then a
    filename. No format: *default_format* (`main`'s terminal UI saves JSON), else the usage (a chat's)."""
    parts = args.split()
    redact = bool(parts) and parts[-1].lower() in ("redact", "-redact", "--redact")
    if redact:
        parts = parts[:-1]
    if not parts:
        return Refused(None) if default_format is None else Request(default_format, None, redact)
    token = parts[0].strip().lower()
    if token not in _FORMATS:
        return Refused(f"Unknown format {token!r} — expected one of: json, md, html")
    return Request(_FORMATS[token], parts[1] if len(parts) > 1 else None, redact)


def saved(record: Saved) -> Record:
    """The record `/save` writes: the rows a person sees or compaction archived (an undone or rewound row stays
    out, as `main`'s `drop_undone_rows` and transcript projection keep them out), `timings` over those rows."""
    messages = [m for m in _messages(record) if m.get("active") or m.get("compacted")]
    return {**record, "messages": messages, "timings": timings(messages)}


def redacted(value: object) -> object:
    """*value* with every string, keys included, through the forced secret redaction (`main`'s
    `redact_session_data`: an explicit `redact` export never writes a raw secret, whatever the profile's
    `security.redact_secrets`); two keys that mask alike are numbered so neither entry is lost."""
    redactor, mode = Redactor(), Mode(force=True)

    def clean(item: object) -> object:
        if isinstance(item, str):
            return str(redactor.redact(item, mode))
        if isinstance(item, list):
            return [clean(v) for v in item]
        if isinstance(item, dict):
            out: dict[object, object] = {}
            for key, inner in item.items():
                masked = clean(key) if isinstance(key, str) else key
                unique, n = masked, 2
                while unique in out:
                    unique, n = f"{masked}#{n}", n + 1
                out[unique] = clean(inner)
            return out
        return item

    return clean(value)


def render(record: object, fmt: str) -> str:
    """The file's text for *fmt* (json, md or html)."""
    match fmt:
        case "json":
            return json.dumps(record, indent=2, ensure_ascii=False, default=str)
        case "md":
            return markdown(_mapping(record))
        case "html":
            return page(_mapping(record))
        case _:
            raise ValueError(f"Unknown save format: {fmt!r}")


def default_name(session: object, fmt: str) -> str:
    """The file's name when none is typed (`main`'s `default_save_filename`), from the session's id."""
    safe = "".join(ch for ch in str(session) if ch.isalnum() or ch in ("-", "_")) or "session"
    return f"hermes_session_{safe}.{fmt}"


# --- Markdown (`main`'s `render_sessions_export(..., fmt="markdown")` of one session) ---

def markdown(session: Saved) -> str:
    sid = _session_id(session)
    lines = [f"# Session: {_heading(str(session.get('title') or '').strip() or sid)}", *_metadata(session), ""]
    shown = [m for m in _messages(session) if m.get("role") != "system"]
    if not shown:
        lines += ["_No messages found._", ""]
    for message in shown:
        role = str(message.get("role") or "unknown")
        stamp = _iso(message.get("timestamp"))
        suffix = f" - {stamp}" if stamp else ""
        text = _text(message.get("content"))
        if role == "tool":
            tool = str(message.get("tool_name") or message.get("name") or "tool")
            lines += [f"## Tool: {_heading(tool)}{suffix}", "", f"<details><summary>{escape(tool)}</summary>", "",
                      _fenced(text), "", "</details>", ""]
        else:
            label = {"user": "User", "assistant": "Assistant"}.get(role, role.title())
            lines += [f"## {label}{suffix}", "", text, ""]
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


def _metadata(session: Saved) -> list[str]:
    lines = [f"- Session ID: `{_session_id(session)}`"]
    for key, label in (("source", "Source"), ("model", "Model")):
        if session.get(key):
            lines.append(f"- {label}: `{session[key]}`")
    if title := session.get("title"):
        lines.append(f"- Title: {' '.join(str(title).splitlines()).strip()}")
    if started := _iso(session.get("started_at")):
        lines.append(f"- Started: {started}")
    if (count := session.get("message_count")) is not None:
        lines.append(f"- Messages: {count}")
    return lines


def _mapping(value: object) -> Saved:
    return value if isinstance(value, Mapping) else {}


def _messages(session: Saved) -> list[Mapping[str, object]]:
    rows = session.get("messages")
    return [m for m in rows if isinstance(m, Mapping)] if isinstance(rows, list) else []


def _text(content: object) -> str:
    if isinstance(content, list):
        return "\n".join(part for part in map(_part, content) if part)
    return "" if content is None else _part(content)


def _part(part: object) -> str:
    if not isinstance(part, dict):
        return part if isinstance(part, str) else str(part)
    for key in ("text", "content"):
        if isinstance(value := part.get(key), str):
            return value
    return json.dumps(part, ensure_ascii=False, sort_keys=True)


def _iso(value: object) -> str | None:
    """A UTC ISO time with a Z; a corrupt cell as its own text (an odd date, never an aborted export)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        moment = (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC)
    elif (ts := epoch(value)) is None:
        return str(value)
    else:
        moment = datetime.fromtimestamp(ts, tz=UTC)
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def _session_id(session: Saved) -> str:
    return str(session.get("id") or session.get("session_id") or "unknown")


def _heading(value: str) -> str:
    return " ".join(str(value).splitlines()).strip() or "unknown"


def _fenced(text: str) -> str:
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}text\n{text}\n{fence}"


# --- the HTML page (`main`'s `generate_html_export`, one session) ---

def _resource(name: str) -> str:
    return resources.files(__package__).joinpath(name).read_text(encoding="utf-8")


def page(session: Saved) -> str:
    icons: dict[str, str] = json.loads(_resource("icons.json"))
    return _resource("page.html").format(
        page_title=_html(session.get("title") or "Hermes Session"),
        sidebar_html="",
        sessions_html=_session_view(session, icons),
        main_margin="0",
        layout_class="layout-single",
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        script_nonce=secrets.token_urlsafe(16),
    )


def _html(text: object) -> str:
    """`main`'s escaping (`'` as `&#39;`), byte for byte."""
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
            .replace("'", "&#39;"))


def _local_time(ts: object) -> str:
    """Local wall time, or N/A for an unset or corrupt cell (never raw text: it would reach the page)."""
    when = epoch(ts) if ts else None
    return datetime.fromtimestamp(when).strftime("%Y-%m-%d %H:%M:%S") if when else "N/A"


def _flat(content: object) -> object:
    if not isinstance(content, list):
        return content
    parts = []
    for part in content:
        if not isinstance(part, dict):
            parts.append(str(part))
        elif part.get("type") == "text":
            parts.append(part.get("text", ""))
        elif part.get("type") == "image_url":
            parts.append("[Image Attachment]")
    return "\n".join(parts)


def _collapsible(kind: str, icon: str, title: str, inner: str, indent: str, chevron: str, outer: str = "") -> str:
    return f"""
{indent}<div class="{outer or kind}">
{indent}    <div class="{kind}-header">
{indent}        {chevron}
{indent}        {icon} {title}
{indent}    </div>
{indent}    <div class="{kind}-content">
{indent}        {inner}
{indent}    </div>
{indent}</div>
{indent}"""


def _messages_html(messages: list[Mapping[str, object]], icons: Mapping[str, str]) -> str:
    chevron = icons["chevron_right"].replace('class="', 'class="chevron ')
    role_icons = {"user": icons["user"], "assistant": icons["bot"], "system": icons["shield"]}
    shown = []
    for i, message in enumerate(messages):
        role = message.get("role", "unknown")
        if role == "session_meta":
            continue
        content = _flat(message.get("content") or "")
        # The role is externally influenced (tool and MCP rows): escaped as text, reduced to a safe class token.
        role_class = "".join(c if c.isalnum() or c in "-_" else "-" for c in str(role).lower())
        delay = f' style="animation-delay: {min(i * 0.05, 1.0)}s"' if i < 10 else ""
        badge = role_icons.get(str(role), icons["terminal"])
        html = (f'<div class="message message-{role_class} active"{delay}>'
                f'  <div class="message-header">'
                f'    <div class="role-badge">{chevron} {badge} {_html(role)}</div>'
                f'    <div class="timestamp">{_local_time(message.get("timestamp", 0))}</div>'
                '  </div>'
                '  <div class="message-body">')
        calls = message.get("tool_calls")
        for call in calls if isinstance(calls, list) else ():
            fn = call.get("function") if isinstance(call, Mapping) else None
            fn = fn if isinstance(fn, Mapping) else {}
            html += _collapsible("tool-call", icons["wrench"], f"Tool Call: {_html(fn.get('name', 'unknown'))}",
                                 f"<pre><code>{_html(fn.get('arguments', '{}'))}</code></pre>", " " * 16, chevron)
        if content:
            text = _html(content)
            html += f'  <div class="content">{f"<pre><code>{text}</code></pre>" if role == "tool" else text}</div>'
        if reasoning := message.get("reasoning") or message.get("reasoning_content"):
            html += _collapsible("reasoning", icons["sparkles"], "Reasoning",
                                 f'<div class="content">{_html(reasoning)}</div>', " " * 12, chevron)
        shown.append(html + "  </div></div>")
    return "\n".join(shown)


def _session_view(session: Saved, icons: Mapping[str, str]) -> str:
    sid = _html(str(session.get("id", "N/A")))
    chevron = icons["chevron_right"].replace('class="', 'class="chevron ')
    system = _collapsible("system-prompt", icons["shield"], "System Prompt (Persona)",
                          f'<div class="content">{_html(session["system_prompt"])}</div>', " " * 12, chevron,
                          outer="system-prompt-section active") if session.get("system_prompt") else ""
    return f"""
        <div class="session-view active" id="view-{sid}">
            <header class="fade-in">
                <h1>{_html(session.get("title") or "Hermes Session")}</h1>
                <div class="meta">
                    <div class="meta-item"><strong>ID:</strong> {sid}</div>
                    <div class="meta-item"><strong>Model:</strong> {_html(session.get("model") or "Unknown")}</div>
                    <div class="meta-item"><strong>Started:</strong> {_local_time(session.get("started_at", 0))}</div>
                </div>
                {system}
            </header>
            <main>
                {_messages_html(_messages(session), icons)}
            </main>
        </div>
        """


__all__ = ["USAGE", "Refused", "Request", "default_name", "markdown", "page", "parse", "redacted", "render", "saved"]
