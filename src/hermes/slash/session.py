"""`/quit`, `/new`, `/clear`, `/redraw`, `/history`, `/title`, `/retry`, `/undo`, `/resume`, `/stop`:
the conversation itself. Each answers a `Reply`; the surface applies its effect.

The destructive ones (`/new`, `/reset`, `/clear`, `/undo`) ask first unless
`approvals.destructive_slash_confirm` is false or the line holds `now`, `--yes` or `-y`."""

import json
import math
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from hermes.agent import Refined
from hermes.core.ids import SessionId, stored_session_id
from hermes.slash.reply import (
    Call,
    Choice,
    Confirm,
    Effect,
    Host,
    Line,
    Reply,
    Rewinds,
    SkillLine,
    Span,
    Tone,
    indent,
    number,
)
from hermes.tools.preview import preview as tool_preview

if TYPE_CHECKING:
    from hermes.store.records import MessageRecord
    from hermes.store.sessions import ListedSession, SessionReader

_SKIP = frozenset({"now", "--yes", "-y"})
_HISTORY_PREVIEW = 400
_INTERNAL_SOURCES = ("kanban", "tool", "oneshot")  # never offered for /resume
_RECENT = 10


def quit_(call: Call[Host]) -> Reply:
    """`/quit`, `/exit`; `--delete` (`-d`) also deletes the conversation on the way out."""
    args = call.args.lower()
    if args in ("--delete", "-d"):
        return Reply(effect=Effect.EXIT, payload="delete")
    if args:
        return Reply.indented(call.host.strings("cli.exit.unknown_argument", argument=args), tone=Tone.DIM)
    return Reply(effect=Effect.EXIT)


def _split_skip(args: str) -> tuple[str, bool]:
    kept = [word for word in args.split() if word.lower() not in _SKIP]
    return " ".join(kept), len(kept) != len(args.split())


def _gate(call: Call, command: str, detail: str, then: str) -> Reply | None:
    """The question to ask before *command* runs, or None when it may run now."""
    from hermes.slash.config import current

    if _split_skip(call.args)[1] or current(call.host, ("approvals", "destructive_slash_confirm"), True) is False:
        return None
    t = call.host.strings
    choices = (Choice("once", t("cli.modal.approve_once"), t("cli.modal.approve_once_detail")),
               Choice("always", t("cli.modal.always_approve"), t("cli.modal.always_approve_detail")),
               Choice("cancel", t("cli.modal.cancel"), t("cli.modal.cancel_detail")))
    confirm = Confirm(command, t("cli.modal.destructive_title", command=command), detail, choices, then,
                      "destructive_slash_confirm")
    return Reply(effect=Effect.CONFIRM, confirm=confirm)


def new(call: Call[Host]) -> Reply:
    """`/new [title]`, `/reset`: a fresh conversation. The title is cleaned and checked now and stored
    with the new conversation's first message."""
    title, _ = _split_skip(call.args)
    asked = _gate(call, "new", "This starts a fresh session.\nThe current conversation history will be discarded.",
                  f"/new now {title}".rstrip())
    if asked is not None:
        return asked
    t = call.host.strings
    lines: list[Line] = []
    if title:
        stored, problem = _clean_title(call.host, title, own=None)
        if problem:
            lines.append(indent(problem))
        title = stored or ""
    lines += [(Span(t("cli.session.new_session_titled", title=title) if title else t("cli.session.new_session")),)]
    call.host.set_setting("pending_title", title or None)  # the new conversation's, stored with its first message
    return Reply(tuple(lines), Effect.NEW_SESSION, title)


def _clean_title(host: Host, title: str, own: str | None) -> tuple[str | None, str]:
    """(the stored form, "") or (None, what to say): too long, nothing printable, or held by another
    conversation."""
    from hermes.store.sessions import TitleRefused, clean_title

    t = host.strings
    try:
        cleaned = clean_title(title)
    except TitleRefused as refused:
        return None, t("cli.session.title_rejected", error=refused)
    if cleaned is None:
        return None, t("cli.session.title_empty_untitled")
    holder = _title_holder(host, cleaned)
    if holder and holder != own:
        return None, t("cli.session.title_error_untitled",
                       error=f"Title '{cleaned}' is already in use by session {holder}")
    return cleaned, ""


def clear(call: Call[Host]) -> Reply:
    """Clear the screen and start over. The surface prints the banner and main's fresh-start line
    (`cli.session.fresh_start`) and a tip after clearing: nothing printed before survives."""
    asked = _gate(call, "clear", "This clears the screen and starts a new session.\n"
                  "The current conversation history will be discarded.", "/clear now")
    if asked is not None:
        return asked
    call.host.set_setting("pending_title", None)
    return Reply(effect=Effect.CLEAR)


def redraw(call: Call[Host]) -> Reply:
    return Reply.indented(call.host.strings("cli.display.ui_redrawn"), tone=Tone.DIM, effect=Effect.REDRAW)


def _conversation(host: Host) -> list[Mapping[str, Any]]:
    return [row for row in host.messages() if row.get("role") != "system"]


def history(call: Call[Host]) -> Reply:
    """The conversation so far (user and assistant rows, tool rows counted); before the first
    message, the recent conversations `/resume` offers."""
    t, rows = call.host.strings, _conversation(call.host)
    if not rows:
        recent = _recent_lines(call.host, "history")
        return Reply(tuple(recent)) if recent else Reply.say(t("cli.session.history_empty"))
    rule = "+" + "-" * 50 + "+"
    lines: list[Line] = [(), (Span(rule),), (Span("|" + t("cli.session.history_title").center(50) + "|"),),
                         (Span(rule),)]
    hidden, index = 0, 0
    stamp = _stamper(call.host)

    def flush() -> None:
        nonlocal hidden
        if hidden:
            key = "one" if hidden == 1 else "other"
            lines.extend([(), indent(t("cli.session.history_tools_header")),
                          (Span(f"    {t(f'cli.session.history_tools_hidden_{key}', count=hidden)}"),)])
            hidden = 0

    for row in rows:
        role = row.get("role")
        if role == "tool":
            hidden += 1
            continue
        if role not in ("user", "assistant"):
            continue
        flush()
        index += 1
        text = "" if row.get("content") is None else str(row.get("content"))
        preview = text[:_HISTORY_PREVIEW] + ("..." if len(text) > _HISTORY_PREVIEW else "")
        if role == "user":
            head = t("cli.session.history_you_header", index=index)
        else:
            head = t("cli.session.history_assistant_header", agent_name="Hermes", index=index)
            calls = len(row.get("tool_calls") or ())
            if not text:
                preview = t("cli.session.history_no_text") if not calls else t(
                    f"cli.session.history_tool_calls_{'one' if calls == 1 else 'other'}", count=calls)
        lines += [(), indent(head + stamp(row)), (Span(f"    {preview}"),)]
    flush()
    return Reply((*lines, ()))


def history_app(call: Call[Host]) -> Reply:
    """`main`'s terminal-UI server form (`tui_gateway` `_format_live_history_output`): one line per shown row,
    numbered, user and assistant text cut at 400 characters, a tool row as its call's argument preview; an
    assistant row with only tool calls, hidden rows and empty rows are left out."""
    calls: dict[str, tuple[str, dict[str, object]]] = {}
    shown: list[str] = []
    for row in call.host.messages():
        role = str(row.get("role") or "")
        requested = row.get("tool_calls") if role == "assistant" else None
        for item in requested if isinstance(requested, (list, tuple)) else ():
            if isinstance(item, Mapping):
                calls[str(item.get("id") or "")] = _call_of(item)
        if role not in ("user", "assistant", "tool", "system") or row.get("display_kind") == "hidden":
            continue
        if role == "tool":
            name, args = calls.get(str(row.get("tool_call_id") or ""), (str(row.get("tool_name") or "tool"), {}))
            text = tool_preview(name, args, 80) or ""
        else:
            text = "" if row.get("content") is None else str(row.get("content")).strip()
            if not text or (role == "user" and text.startswith("[System:")):   # a stored gateway notice
                continue
        text = f"{text[:400]}..." if len(text) > 400 else text
        label = {"user": "You", "assistant": "Hermes"}.get(role, role.title())
        shown.append(f"[{label} #{len(shown) + 1}] {text or '(no text)'}")
    if not shown:
        return Reply.say("No conversation history yet.")
    return Reply.say("Conversation History", "─" * 40, *shown)


def _call_of(item: Mapping[object, object]) -> tuple[str, dict[str, object]]:
    """A stored tool call's name and arguments (OpenAI's `function` shape, or flat)."""
    function = item.get("function")
    spec = function if isinstance(function, Mapping) else item
    raw = spec.get("arguments")
    try:
        args = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        args = None
    return str(spec.get("name") or "tool"), {str(k): v for k, v in args.items()} if isinstance(args, Mapping) else {}


def _stamper(host: Host) -> Any:
    """`  [HH:MM]` after a row's header when timestamps are on and the row holds its time."""

    on = bool(host.setting("timestamps"))
    display = host.config.get("display")
    fmt = display.get("timestamp_format") if isinstance(display, Mapping) else None
    fmt = fmt if isinstance(fmt, str) and fmt else "%H:%M"

    def stamp(row: Mapping[str, Any]) -> str:
        value = row.get("timestamp") if on else None
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not value:
            return ""
        try:
            return f"  [{datetime.fromtimestamp(value).strftime(fmt)}]"
        except (ValueError, OSError, OverflowError):
            return ""

    return stamp


def relative_time(ts: float | None, now: float) -> str:
    """`just now`, `5m ago`, `3h ago`, `yesterday`, `4d ago`, else the local date; `?` when unknown."""

    if not ts or not isinstance(ts, (int, float)) or math.isnan(ts) or not 0.0 <= ts <= 4_200_000_000.0:
        return "?"
    delta = now - ts
    for bound, unit in ((60, None), (3600, 60), (86400, 3600)):
        if delta < bound:
            return "just now" if unit is None else f"{int(delta / unit)}{'m' if unit == 60 else 'h'} ago"
    if delta < 172800:
        return "yesterday"
    if delta < 604800:
        return f"{int(delta / 86400)}d ago"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


# --- the stored conversations ---------------------------------------------------------------------

def _reader_do[T](host: Host, use: Callable[[SessionReader], T], empty: T) -> T:
    """*use*(SessionReader) over state.db opened read-only; *empty* when there is none to read."""

    from hermes.store import StoreError
    from hermes.store.sessions import Unsupported, inspect_history

    try:
        with inspect_history(host.home.path) as reader:
            return empty if reader is None else use(reader)
    except (sqlite3.Error, StoreError, Unsupported):
        return empty


def _recent(host: Host) -> list[ListedSession]:
    """The conversations /resume offers by number: this surface's, newest started first, not this one."""
    from hermes.store.sessions import SessionFilter

    admit = SessionFilter(sources=("cli",), exclude_sources=_INTERNAL_SOURCES)
    listed = _reader_do(host, lambda reader: reader.list_conversations(admit, _RECENT * 4, by_start=True), [])
    return [row for row in listed if row.id != host.session_id][:_RECENT]


def _recent_lines(host: Host, reason: str) -> list[Line]:

    rows = _recent(host)
    if not rows:
        return []
    t, now = host.strings, time.time()
    head = (Span(t("cli.session.recent_intro")),) if reason == "history" else indent(t("cli.session.recent_header"))
    lines: list[Line] = [(), head, (),
                         (Span(f"  {'#':<3} {t('cli.session.column_title'):<32} {t('cli.session.column_preview'):<40}"
                               f" {t('cli.session.column_last_active'):<13} {t('cli.session.column_id')}"),),
                         (Span(f"  {'─' * 3} {'─' * 32} {'─' * 40} {'─' * 13} {'─' * 24}"),)]
    for position, row in enumerate(rows, start=1):
        lines.append((Span(f"  {position:<3} {row.title or '—':<32} {(row.preview or '')[:38]:<40} "
                           f"{relative_time(row.last_active, now):<13} {row.id}"),))
    return [*lines, (), indent(t("cli.session.resume_usage")), indent(t("cli.session.resume_example")), ()]


def _title_holder(host: Host, title: str) -> str | None:
    from hermes.store.sessions import SessionFilter

    def find(reader: SessionReader) -> str | None:
        rows = reader.list_conversations(SessionFilter(listable_only=False, include_archived=True), -1)
        return next((row.id for row in rows if row.title == title), None)

    return _reader_do(host, find, None)


def _stored_title(host: Host, session_id: str) -> tuple[bool, str | None]:
    """(whether the conversation is stored yet, its title)."""
    from hermes.store.sessions import SessionStore

    found = _reader_do(host, lambda reader: SessionStore(reader.db).row(session_id), None)
    return (found is not None, found[0] if found else None)


def title(call: Call[Host]) -> Reply:
    """`/title`: this conversation's id and title. `/title <name>`: rename it. Before its first
    message the conversation has no row yet: the name is held (`pending_title`) for the surface to
    store with it, and both answers read as main's, whose gateway creates the row at start."""
    t, host = call.host.strings, call.host
    session_id = host.session_id or ""
    if not call.args:
        _, current = _stored_title(host, session_id)
        current = current or host.setting("pending_title")
        line = t("cli.title.current", title=current) if current else t("cli.title.none_set_usage")
        return Reply.indented(t("cli.title.session_id", session_id=session_id), line)
    from hermes.store.sessions import TitleRefused, clean_title

    try:
        cleaned = clean_title(call.args)
    except TitleRefused as refused:
        return Reply.indented(str(refused))
    if cleaned is None:
        return Reply.indented(t("cli.title.empty_after_cleanup"))
    stored, _ = _stored_title(host, session_id)
    if stored:
        return Reply.indented(_rename(host, session_id, cleaned))
    holder = _title_holder(host, cleaned)
    if holder:
        return Reply.indented(t("cli.title.already_in_use", title=cleaned, session_id=holder))
    host.set_setting("pending_title", cleaned)
    return Reply.indented(t("cli.title.set", title=cleaned), effect=Effect.SETTING, payload="pending_title")


def _rename(host: Host, session_id: str, cleaned: str) -> str:
    from hermes.store.sessions import SessionStore, TitleRefused, open_state

    db = open_state(host.home.path)
    try:
        renamed = SessionStore(db).rename(session_id, cleaned)
    except TitleRefused as refused:
        return str(refused)
    finally:
        db.close()
    t = host.strings
    return t("cli.title.set", title=cleaned) if renamed else t("gateway.shared.session_not_found")


def _retry_text(content: object) -> str:
    """Flatten only plain text parts. Dropping other parts would change the prompt on retry."""
    pieces: list[str] = []
    for part in content if isinstance(content, list | tuple) else (content,):
        if isinstance(part, str):
            pieces.append(part)
        elif not isinstance(part, Mapping):
            raise ValueError("retry does not support non-text content")
        elif part.get("type") not in ("text", "input_text", "output_text"):
            raise ValueError("retry does not support media or unknown content parts")
        elif set(part) - {"text", "type"}:
            raise ValueError("retry cannot losslessly flatten annotated text parts")
        elif not isinstance(part.get("text"), str):
            raise ValueError("retry text parts must contain text")
        else:
            pieces.append(part["text"])
    text = "".join(pieces).strip()
    if not text:
        raise ValueError("retry found no text to send")
    return text


def retry(call: Call[Rewinds]) -> Reply:
    """Take the last exchange back and send its user message again."""
    t, rows = call.host.strings, _conversation(call.host)
    if not rows:
        return Reply.say(t("cli.session.retry_no_messages"))
    if call.host.busy:
        return Reply.indented(t("cli.commands.shared.agent_busy", command="/retry"))
    host = call.host
    try:
        target = host.retry_target()
        if target is None:
            return Reply.say(t("cli.session.retry_no_user_message"))
        if target.attachments:
            raise ValueError("retry does not support media or unknown content parts")
        text = target.content if isinstance(target.content, SkillLine) else _retry_text(target.content)
        if host.rewind(1) is None:
            return Reply.say(t("cli.session.retry_no_user_message"))
    except ValueError as error:
        return Reply.say(t("cli.session.retry_unsafe", error=error))
    return Reply.say(t("cli.session.retrying", preview=_preview(text)), effect=Effect.SUBMIT, payload=text)


def undo(call: Call[Rewinds]) -> Reply:
    """`/undo [N]`: after a yes, the newest N user turns (1 by default) leave the conversation and the
    oldest of them goes back into the composer, not sent."""
    t = call.host.strings
    args, _ = _split_skip(call.args)
    words = args.split()
    turns = 1
    if words:
        try:
            turns = max(1, int(words[0]))
        except ValueError:
            return Reply.say(t("cli.undo.invalid_count", value=repr(words[0])))
    if not _conversation(call.host):
        return Reply.say(t("cli.session.undo_no_messages"))
    detail = t("cli.undo.removes_last_exchange") if turns == 1 else t("cli.undo.removes_last_turns", count=turns)
    asked = _gate(call, "undo", detail, f"/undo now {turns}")
    if asked is not None:
        return asked
    if call.host.busy:
        return Reply.indented(t("cli.commands.shared.agent_busy", command="/undo"))
    try:
        rewound = call.host.rewind(turns)
    except ValueError as error:
        return Reply.say(str(error))
    if rewound is None:
        return Reply.say(t("cli.session.undo_no_user_message"))
    taken, text, removed = rewound
    key = "cli.session.undo_ok_one" if taken == 1 else "cli.session.undo_ok_other"
    remaining = len(_conversation(call.host))
    return Reply.say(t(key, count=taken, messages=removed, backup=_preview(text)),
                     f"  {t('cli.session.undo_remaining', count=remaining)}", effect=Effect.DRAFT, payload=text)


def retry_app(call: Call[Rewinds]) -> Reply:
    """`/retry` in the terminal UI and the desktop: `main`'s `command.dispatch` `_cmd_retry`: the last
    exchange leaves and its user message is sent again, with no line of its own."""
    host = call.host
    if host.session_id is None:
        return Reply.say("no active session to retry", tone=Tone.ERROR)
    if host.busy:
        return Reply.say(app_busy("retry"), tone=Tone.ERROR)
    try:
        target = host.retry_target()
        if target is None:
            return Reply.say("no previous user message to retry", tone=Tone.ERROR)
        if target.attachments:
            raise ValueError("retry does not support media or unknown content parts")
        text = target.content if isinstance(target.content, SkillLine) else _retry_text(target.content)
        if host.rewind(1) is None:
            return Reply.say("no previous user message to retry", tone=Tone.ERROR)
    except ValueError as error:
        return Reply.say(str(error), tone=Tone.ERROR)
    return Reply(effect=Effect.SUBMIT, payload=text)


def undo_app(call: Call[Rewinds]) -> Reply:
    """`/undo [N]` in the terminal UI and the desktop: `main`'s `command.dispatch` `_cmd_undo`, which
    asks nothing first: the newest N user turns leave and the oldest goes back into the composer."""
    host, typed = call.host, call.args.strip()
    if host.session_id is None:
        return Reply.say("no active session to undo", tone=Tone.ERROR)
    if host.busy:
        return Reply.say(app_busy("undo"), tone=Tone.ERROR)
    try:
        turns = max(int(typed.split()[0]), 1) if typed else 1
    except ValueError:
        return Reply.say(f"undo: invalid count {typed!r} — use /undo or /undo N", tone=Tone.ERROR)
    try:
        rewound = host.rewind(turns)
    except ValueError as error:
        return Reply.say(str(error), tone=Tone.ERROR)
    if rewound is None:
        return Reply.say("no user messages to undo", tone=Tone.ERROR)
    taken, text, removed = rewound
    word = "turn" if taken == 1 else "turns"
    return Reply.say(f"↶ Undid {taken} {word} ({removed} message(s)). Edit and resubmit, or send a new message.",
                     effect=Effect.DRAFT, payload=text)


def retry_chat(call: Call[Rewinds]) -> Reply:
    """`/retry` in a chat: `main`'s gateway `_handle_retry_command`: the last exchange leaves and its
    user message is sent again as the chat's next turn; the reply is the agent's."""
    t, host = call.host.strings, call.host
    try:
        target = host.retry_target()
        if target is None:
            return Reply.say(t("gateway.retry.no_previous"))
        if target.attachments:
            raise ValueError("retry does not support media or unknown content parts")
        text = target.content if isinstance(target.content, SkillLine) else _retry_text(target.content)
        if host.rewind(1) is None:
            return Reply.say(t("gateway.retry.failed_unchanged"))
    except ValueError as error:
        return Reply.say(t("gateway.retry.unsafe", error=error))
    return Reply(effect=Effect.SUBMIT, payload=text)


def undo_chat(call: Call[Rewinds]) -> Reply:
    """`/undo [N]` in a chat: `main`'s gateway `_handle_undo_command`, after the destructive-command
    question (asked before the count is read, as `main`'s gate runs first); it echoes the oldest
    removed message for the user to copy and send again."""
    t = call.host.strings
    args, _ = _split_skip(call.args)
    words = args.split()
    count = number(words[0]) if words else None
    many = count is not None and count > 1
    detail = t("cli.undo.removes_last_turns", count=count) if many else t("cli.undo.removes_last_exchange")
    asked = _gate(call, "undo", detail, f"/undo now {args}".rstrip())
    if asked is not None:
        return asked
    try:
        turns = max(1, int(words[0])) if words else 1
    except ValueError:
        return Reply.say(t("gateway.undo.invalid_count", arg=words[0]))
    try:
        rewound = call.host.rewind(turns)
    except ValueError as error:
        return Reply.say(str(error))
    if rewound is None:
        return Reply.say(t("gateway.undo.nothing"))
    taken, text, removed = rewound
    preview = text[:200] + "..." if len(text) > 200 else text
    return Reply.say(t("gateway.undo.removed", turns=taken, count=removed, preview=preview))


def app_busy(command: str) -> str:
    """`main`'s refusal of a history change while a reply streams (`tui_gateway.user_messages.busy_message`)."""
    return (f"session busy — Hermes is still replying. Stop the current reply first (Stop button, "
            f"or Ctrl+C in a terminal), then run /{command}.")


def _preview(text: str) -> str:
    return f"{text[:60]}{'...' if len(text) > 60 else ''}"


def resume(call: Call[Host]) -> Reply:
    """`/resume`: the recent conversations by number. `/resume <number|id|title>`: switch to it."""
    t, host = call.host.strings, call.host
    if host.busy:
        return Reply.indented(t("cli.commands.shared.agent_busy", command="/resume"))
    target = call.args
    if len(target) >= 2 and target[0] + target[-1] in {"<>", "[]", '""', "''"}:
        target = target[1:-1].strip()
    if not target:
        recent = _recent_lines(host, "resume")
        usage = indent(t("cli.commands.resume.usage"))
        return Reply((usage, *recent)) if recent else Reply((usage, indent(t("cli.commands.resume.tip_find_sessions"))))
    if (index := number(target)) is not None:
        rows = _recent(host)
        if not 1 <= index <= len(rows):
            text = t("gateway.resume.out_of_range", index=index)
            return Reply(tuple(indent(line) for line in text.splitlines()))
        found: str | None = rows[index - 1].id
    else:
        found = _by_name(host, target)
    if found is None:
        return Reply.indented(t("cli.commands.resume.not_found", target=target),
                              t("cli.commands.resume.not_found_hint"))
    if found == host.session_id:
        return Reply.indented(t("cli.commands.resume.already_on"))
    # This chat stays when the other cannot continue (its messages are missing from state.db).
    if (missing := _history_missing(host, stored_session_id(found))) is not None:
        return Reply.indented(missing)
    host.set_setting("pending_title", None)
    return Reply((indent(_resumed_line(host, found)),), Effect.RESUME, found)


def _by_name(host: Host, name: str) -> str | None:
    from hermes.store.sessions import SessionFilter

    def find(reader: SessionReader) -> str | None:
        exact = reader.resolve_id(name)
        if exact:
            return exact
        rows = reader.list_conversations(SessionFilter(listable_only=False, include_archived=True), -1)
        return next((row.id for row in rows if row.title == name), None)

    return _reader_do(host, find, None)


def _history_missing(host: Host, session: SessionId) -> str | None:
    """The refusal `Session.resume` would raise for *session* (`HistoryMissing`), in words; None when its history
    is whole."""
    from hermes.store import HistoryMissing
    from hermes.store.sessions import SessionStore

    def check(reader: SessionReader) -> str | None:
        stored = SessionStore(reader.db).load(session)
        try:
            if stored is not None:
                stored.require_history()
        except HistoryMissing as missing:
            return str(missing)
        return None

    return _reader_do(host, check, None)


def _resumed_line(host: Host, session_id: str) -> str:
    from hermes.store.sessions import SessionStore

    def facts(reader: SessionReader) -> tuple[str | None, Sequence[MessageRecord]]:
        store = SessionStore(reader.db)
        row = store.row(session_id)
        return (row[0] if row else None), store.messages(session_id)

    title_text, rows = _reader_do(host, facts, (None, ()))
    rows = [row for row in rows if row.role != "session_meta"]
    shown = f' "{title_text}"' if title_text else ""
    t = host.strings
    if not rows:
        return t("cli.commands.resume.resumed_empty", session_id=session_id, title=shown)
    users = sum(1 for row in rows if row.role == "user")
    key = "one" if users == 1 else "other"
    return t(f"cli.commands.resume.resumed_{key}", session_id=session_id, title=shown, count=users, total=len(rows))


def stop(call: Call[Host]) -> Reply:
    """Stop the running turn (as Ctrl+C does), then the background work: a host that cannot reach the
    conversation's background work (the classic REPL) has none to stop."""
    t = call.host.strings
    none = indent(t("cli.commands.stop.none_running"))
    if call.host.busy:
        return Reply((indent(t("cli.tui.interrupting")), none), Effect.INTERRUPT)
    return Reply((none,))


@dataclass(frozen=True, slots=True)
class Stopped:
    turn: bool          # a running turn was asked to stop
    running: int        # background processes running when the stop came
    processes: int      # of those, how many it stopped


class StopsWork(Host, Protocol):
    def stop_work(self) -> Stopped:
        """`main`'s interrupt-then-dispatch order: take the conversation's running background processes as they
        are now, stop the running turn, then stop those processes (an explicit user stop); never another
        conversation's, and never a process a later turn starts."""
        ...


def stop_app(call: Call[StopsWork]) -> Reply:
    """`/stop` in the terminal UI and the desktop: the running turn, then the background processes the
    conversation started, in the words of `main`'s `_stop_background_work` (main's terminal UI kills them on its
    server, `_mirror_stop`, though its slash worker cannot see them and says none run)."""
    t = call.host.strings
    done = call.host.stop_work()
    lines = [indent(t("cli.tui.interrupting"))] if done.turn else []
    if done.running:
        lines += [indent(t("cli.commands.stop.stopping", count=done.running)),
                  indent(t("cli.commands.stop.stopped", count=done.processes))]
    else:
        lines.append(indent(t("cli.commands.stop.none_running")))
    return Reply(tuple(lines))


def autoprune(call: Call[Host]) -> Reply:
    return Reply.say("", _autoprune(call), "")


def _autoprune(call: Call[Host]) -> str:
    """The same explicit /autoprune decision for interactive, RPC and messaging clients."""
    from hermes.core.config import retention
    from hermes.core.config.store import Unreadable
    from hermes.core.profiles.ownership import ProfileOwner
    from hermes.store.prune_advisor import disk, size

    home, environ = call.host.home.path, call.host.environ
    owner = ProfileOwner.bind(home)
    if reason := owner.problem():
        return reason
    try:
        current = retention.choice(home, environ)
        action = call.args.strip().lower()
        state = "on" if current.enabled else "off"
        match action:
            case "on" | "enable" | "yes":
                value = True
            case "off" | "disable" | "no":
                value = False
            case "later" | "snooze":
                value = None
            case _:
                current.validate()
                snap = disk(home)
                space = (f" state.db {size(snap.size)}; {size(snap.free)} free of {size(snap.total)}"
                         f"{' (low)' if snap.low else ''}." if snap else "")
                return (f"Auto-prune is {state} ({current.origin}), retention {current.days} days.{space} "
                        "Usage: /autoprune on | off | later")
        if current.origin is retention.Origin.MANAGED:
            return f"Auto-prune is {state}, set by your administrator; it cannot be changed here."
        if value is None:
            retention.later(owner, environ)
            return "OK, I'll ask again in a week if the disk is still low."
        retention.save(owner, environ, value)
        if value:
            return "Auto-prune is on: ended sessions inactive past retention_days are deleted once a day."
        return "Auto-prune is off and you will not be asked again. `hermes sessions prune` still works any time."
    except (OSError, Unreadable, ValueError):
        return retention.SAVE_FAILED


@dataclass(frozen=True, slots=True)
class SideAnswer:
    """What side work (`/btw`, `/bg`) came to: its answer, else why there is none (`error`); `raised` when the work
    itself failed, not the model's turn."""

    task: str
    text: str = ""
    error: str = ""
    raised: bool = False


@dataclass(frozen=True, slots=True)
class Produced:
    """An answer the agent produced, for the surface to deliver with what it carries (`main`'s background delivery:
    the `MEDIA:` files named in *text* go after it as files; no text and no file: *header* + *empty*)."""

    header: str
    text: str
    empty: str

    def line(self) -> str:
        """The same as one line, where a surface sends no files."""
        return self.header + (self.text or self.empty)


class Asides(Host, Protocol):
    def ask_aside(self, question: str, words: Callable[[SideAnswer], str]) -> str | None:
        """Start answering *question* from a snapshot of the conversation, beside its turns (tools denied, nothing
        stored); once answered, the line *words* makes of it goes where this surface shows a later line (the
        conversation's notices; the chat that asked). The task's id; None without a conversation to ask (nothing
        said yet)."""
        ...


def btw_app(call: Call[Asides]) -> Reply:
    """`/btw <question>` in the terminal UI and the desktop (`main`'s ui-tui `btw`, `prompt.btw`): a side
    question answered from a snapshot of the conversation while it carries on; the answer comes later as
    `[btw "<question>"] <answer>` (`main`'s terminal UI prints `btw.complete` so; a failure says `error: <why>`)."""
    question = call.args.strip()
    if not question:
        return Reply.say("/btw <question>")
    head = f'[btw "{question}"] '
    task = call.host.ask_aside(question, lambda said: head + (f"error: {said.error}" if said.error else said.text))
    if task is None:
        return Reply.say("no active session for /btw", tone=Tone.ERROR)
    return Reply.say(f"btw {task} — answering from a conversation snapshot")


def btw_chat(call: Call[Asides]) -> Reply:
    """`/btw <question>` in a chat (`main`'s gateway `_handle_btw_command`): acknowledged at once, answered from a
    snapshot of the conversation while its turn carries on, the answer sent to the chat as its own message."""
    t, question = call.host.strings, call.args.strip()
    if not question:
        return Reply.say(t("gateway.btw.usage"))
    shown = _preview(question)

    def words(said: SideAnswer) -> str:
        if said.error:
            return t("gateway.btw.failed", preview=shown, error=said.error)
        return t("gateway.btw.answer", preview=shown, answer=said.text)

    if call.host.ask_aside(question, words) is None:
        return Reply.say(t("gateway.btw.no_history"))
    return Reply.say(t("gateway.btw.started", preview=shown))


class Backgrounds(Host, Protocol):
    def background(self, prompt: str, words: Callable[[SideAnswer], str | Produced]) -> str | None:
        """Start *prompt* as a conversation of its own beside this one; once it ends, what *words* makes of it goes
        where this surface shows a later line (a `Produced` answer with its files, where the surface sends files).
        The task's id, None without a conversation."""
        ...


def bg_app(call: Call[Backgrounds]) -> Reply:
    """`/bg <prompt>` (`/background`) in the terminal UI and the desktop (`main`'s ui-tui `bg`,
    `prompt.background`): the prompt runs as a separate conversation on this one's route while this one
    carries on; its answer comes later as `[bg <task>] <answer>` (a failure: `error: <why>`)."""
    prompt = call.args.strip()
    if not prompt:
        return Reply.say("/bg <prompt>")

    def words(said: SideAnswer) -> str:
        return f"[bg {said.task}] " + (said.text or (f"error: {said.error}" if said.raised else said.error))

    task = call.host.background(prompt, words)
    if task is None:
        return Reply.say("no active session for /bg", tone=Tone.ERROR)
    return Reply.say(f"bg {task} started")


def bg_chat(call: Call[Backgrounds]) -> Reply:
    """`/bg <prompt>` in a chat (`main`'s gateway `_handle_background_command`, gateway/run_background.py): started
    at once as a conversation of its own; its answer comes to the chat under main's header, or main's failure
    line when the run itself failed."""
    t, prompt = call.host.strings, call.args.strip()
    if not prompt:
        return Reply.say(t("gateway.background.usage"))
    shown = _preview(prompt)

    def words(said: SideAnswer) -> str | Produced:
        if said.raised:
            return t("gateway.background.failed", preview=_one_line(prompt))
        header = t("gateway.background.complete_header", preview=shown)
        if said.error and not said.text:
            return header + t("gateway.shared.error_prefix", error=said.error)
        return Produced(header, said.text, t("gateway.background.no_response"))

    task = call.host.background(prompt, words)
    if task is None:   # a chat always has its conversation's id; kept for the type (main has no such case)
        return Reply.say("no active session for /bg", tone=Tone.ERROR)
    return Reply.say(t("gateway.background.started", preview=shown, task_id=task))


def _one_line(text: str, limit: int = 60) -> str:
    """`main`'s `_bg_prompt_preview`: the prompt on one line, cut with an ellipsis."""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


class Refines(Host, Protocol):
    def refine(self, focus: str) -> Refined | None:
        """Review the conversation now for memory and skills, *focus* first, in the background (`Session.refine`);
        what it saves is reported later where the surface shows such lines. None when the conversation is not
        stored (nothing said yet). Raises ValueError with the user's words when it may not change."""
        ...


def refine(call: Call[Refines]) -> Reply:
    """`/refine [focus]` on every surface, in the words of `main`'s terminal UI (`tui_gateway`
    `_format_live_refine_output`) and gateway (`_handle_refine_command`), which are the same: review this
    conversation now, whatever the automatic review's cadence or `enabled` say (main #87250), and report what it
    saved when done ("💾 Self-improvement review: ...")."""
    t, focus = call.host.strings, call.args.strip()
    if call.host.busy:
        return Reply.say(t("gateway.shared.agent_running_retry_later", command="refine"))
    try:
        done = call.host.refine(focus)
    except ValueError as error:
        return Reply.say(str(error), tone=Tone.ERROR)
    if done is None:
        return Reply.say(t("gateway.refine.nothing_yet"))
    if done is Refined.EMPTY:
        return Reply.say(t("gateway.refine.empty"))
    # UNAVAILABLE on these surfaces is a review of this conversation still running (cron runs are refused above):
    # `main` joins it and answers as started (`prepare_background_review_run` returns None, gateway/session_refine.py).
    tail = t("gateway.refine.focus_suffix", focus=focus) if focus else ""
    return Reply.say(t("gateway.refine.started", focus_suffix=tail))
