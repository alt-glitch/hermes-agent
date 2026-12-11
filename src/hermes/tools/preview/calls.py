"""One tool call in a few words: the preview beside a tool's name on a progress line, and the
labels a bridged or MCP call shows instead of a bare name.

Built from the call's arguments only, never its result, so a line can be drawn the moment the call
starts. Secrets a browser call types are masked first (`typed_text`), and a command's invisible
characters are spelled out (`approval.display.visible`), because the line sits under the approval
prompt and must not hide what will run.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Any

from hermes.tools.approval.display import visible
from hermes.tools.preview.shell import summarize_shell
from hermes.tools.preview.typed_text import mask_typed

Strings = Callable[..., str]
Args = Mapping[str, Any]

# The English catalog entries a preview uses (`locales/en.yaml`); a caller passes its own `t` for
# the user's language.
ENGLISH: Mapping[str, str] = {
    "display.preview.shell_plus_one": "{first} + {count} command",
    "display.preview.shell_plus_many": "{first} + {count} commands",
    "display.preview.delegate_tasks": "{count} tasks: {goals}",
    "display.preview.delegate_parallel_tasks": "{count} parallel tasks",
    "display.preview.todo_verb_updating": "updating",
    "display.preview.todo_verb_planning": "planning",
    "display.preview.todo_reading": "reading task list",
    "display.preview.todo_tasks": "{verb} {count} task(s)",
    "display.preview.missing_old_text": "<missing old_text>",
    "display.preview.send_message_to": 'to {target}: "{message}"',
    "display.preview.session_search_recall": 'recall: "{query}"',
    "cli.shared.n_more": "{count} more",
    "display.verb.web_search": "Searching the web", "display.verb.web_extract": "Reading",
    "display.verb.browser_navigate": "Browsing", "display.verb.browser_click": "Clicking",
    "display.verb.browser_type": "Typing", "display.verb.read_file": "Reading", "display.verb.write_file": "Writing",
    "display.verb.patch": "Editing", "display.verb.search_files": "Searching files", "display.verb.terminal": "Running",
    "display.verb.execute_code": "Running code", "display.verb.image_generate": "Generating image",
    "display.verb.video_generate": "Generating video", "display.verb.text_to_speech": "Generating speech",
    "display.verb.vision_analyze": "Looking at the image", "display.verb.session_search": "Searching past sessions",
    "display.verb.skill_view": "Reading skill", "display.verb.skills_list": "Listing skills",
    "display.verb.skill_manage": "Updating skill", "display.verb.delegate_task": "Delegating",
    "display.verb.cronjob_manage": "Scheduling", "display.verb.clarify": "Asking",
    "display.verb.memory": "Updating memory",
    "display.verb.todo_list": "Updating tasks",
}


def english(key: str, **values: object) -> str:
    template = ENGLISH.get(key)
    return key if template is None else template.format(**values)


PRIMARY: Mapping[str, str] = {
    "terminal": "command", "web_search": "query", "web_extract": "urls", "read_file": "path", "write_file": "path",
    "patch": "path", "search_files": "pattern", "browser_navigate": "url", "browser_click": "ref",
    "browser_type": "text", "image_generate": "prompt", "text_to_speech": "text", "vision_analyze": "question",
    "skill_view": "name", "skills_list": "category", "cronjob_manage": "action", "execute_code": "code",
    "browser_exec": "code", "delegate_task": "goal", "skill_manage": "name",
}
_FALLBACK_KEYS = ("query", "text", "command", "path", "name", "prompt", "code", "goal")
DEFAULT_EMOJI = "⚡"
_MCP_PREFIX = "mcp__"
_APP_TITLES: Mapping[str, str] = {
    "discord": "Discord", "figma": "Figma", "github": "GitHub", "gmail": "Gmail", "googlecalendar": "Google Calendar",
    "googledocs": "Google Docs", "googledrive": "Google Drive", "jira": "Jira", "linear": "Linear", "notion": "Notion",
    "outlook": "Outlook", "slack": "Slack", "stripe_mcp": "Stripe", "todoist": "Todoist",
}


@cache
def _emoji_table() -> Mapping[str, str]:
    return json.loads((Path(__file__).parent / "emoji.json").read_text(encoding="utf-8"))


def emoji(tool: str, default: str = DEFAULT_EMOJI) -> str:
    """The emoji a tool's line shows (each stock tool's own; *default* for the rest)."""
    return _emoji_table().get(tool) or default


# --- text helpers ----------------------------------------------------------------------------------


def _flat(text: str) -> str:
    return " ".join(text.split())


def cut(text: str, limit: int) -> str:
    """At most *limit* characters, ending in `...` when cut; 0 means no limit."""
    if limit <= 0 or len(text) <= limit:
        return text
    return "." * limit if limit <= 3 else text[: limit - 3] + "..."


def _clip(text: str, n: int) -> str:
    return text[:n] + ("..." if len(text) > n else "")


# --- one tool each ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Call:
    args: Args
    limit: int
    t: Strings
    friendly: bool


def _browser_exec(c: _Call) -> str | None:
    code = str(c.args.get("code", "") or "")
    first = code.strip().split("\n", 1)[0].strip()
    step = first.lstrip("#").strip() if first.startswith("#") else ""
    if step:
        return cut(step if len(step) <= 80 else step[:79] + "…", c.limit)
    return cut(_flat(code), c.limit) or None


def _delegate(c: _Call) -> str | None:
    action = str(c.args.get("action") or "").strip().lower()
    if action in ("list", "steer", "stop"):
        return cut(f"{action} {str(c.args.get('subagent_id') or '').strip()}".strip(), c.limit)
    tasks = c.args.get("tasks")
    if tasks and isinstance(tasks, list):
        goals = [cut(("?" if g is None else _flat(str(g))) or "?", 40)
                 for g in (task.get("goal") for task in tasks if isinstance(task, dict))]
        text = (c.t("display.preview.delegate_tasks", count=len(goals), goals=" | ".join(goals)) if goals
                else c.t("display.preview.delegate_parallel_tasks", count=len(tasks)))
        return cut(text, c.limit)
    goal = c.args.get("goal", "")
    return None if goal is None else cut(_flat(str(goal)), c.limit) or None


def _process(c: _Call) -> str | None:
    action, sid, data, timeout = (c.args.get(k) for k in ("action", "session_id", "data", "timeout"))
    parts = [str(action) if action else "", str(sid)[:16] if sid else "",
             f'"{_flat(str(data)[:20])}"' if data else "", f"{timeout}s" if timeout and action == "wait" else ""]
    return " ".join(p for p in parts if p) or None


def _todo(c: _Call) -> str:
    todos = c.args.get("todos")
    if todos is None:
        return c.t("display.preview.todo_reading")
    merging = c.args.get("merge", False)
    verb = c.t("display.preview.todo_verb_updating" if merging else "display.preview.todo_verb_planning")
    return c.t("display.preview.todo_tasks", verb=verb, count=len(todos))


def _shell(key: str) -> Callable[[_Call], str | None]:
    def build(c: _Call) -> str | None:
        command = c.args.get(key)
        return None if command is None else cut(summarize_shell(visible(str(command)), c.t), c.limit) or None
    return build


def _lines(args: Args) -> str:
    offset, limit = args.get("offset"), args.get("limit")
    if not isinstance(offset, int) or offset <= 0:
        return ""
    return f"L{offset}-{offset + limit - 1}" if isinstance(limit, int) and limit > 1 else f"L{offset}"


def _read_file(c: _Call) -> str | None:
    path = c.args.get("path") or c.args.get("file") or c.args.get("filepath")
    if path is None:
        return None
    name = PurePosixPath(str(path).replace("\\", "/")).name or str(path)
    return cut(f"{name} {_lines(c.args)}".strip(), c.limit) or None


def _memory(c: _Call) -> str:
    op: Args = c.args
    more = ""
    ops = c.args.get("operations")
    if isinstance(ops, list) and ops:
        op = ops[0] if isinstance(ops[0], dict) else {}
        more = f" ({c.t('cli.shared.n_more', count=len(ops) - 1)})" if len(ops) > 1 else ""
    action, target = op.get("action", ""), c.args.get("target", "")
    if action == "add":
        return f'+{target}: "{_clip(_flat(op.get("content") or op.get("new_text") or ""), 25)}"{more}'
    if action in ("replace", "patch", "remove"):
        old = _flat(op.get("old_text") or "") or c.t("display.preview.missing_old_text")
        return f'{"-" if action == "remove" else "~"}{target}: "{old[:20]}"{more}'
    return action


def _send_message(c: _Call) -> str:
    message = cut(_flat(c.args.get("message", "")), 20)
    return c.t("display.preview.send_message_to", target=c.args.get("target", "?"), message=message)


def _skill_view(c: _Call) -> str | None:
    name = _flat(str(c.args.get("name") or ""))
    file_path = c.args.get("file_path")
    if file_path:
        name = f"{name} → {_flat(str(file_path))}" if name else _flat(str(file_path))
    return cut(name, c.limit) or None


def _clarify(c: _Call) -> str | None:
    questions = c.args.get("questions")
    first = questions[0] if isinstance(questions, list) and questions else None
    if not isinstance(first, dict):
        return None
    return cut(_flat(str(first.get("question") or "")), c.limit) or None


def _session_search(c: _Call) -> str:
    return c.t("display.preview.session_search_recall", query=_clip(_flat(c.args.get("query", "")), 25))


def _bridge(tool: str) -> Callable[[_Call], str | None]:
    def build(c: _Call) -> str | None:
        found = labels(tool, c.args, t=c.t) if c.friendly else []  # only the label's text is shown
        if not found:
            return _primary(tool, c)
        extra = f" +{len(found) - 1}" if len(found) > 1 else ""
        return cut(f"{found[0].text}{extra}", c.limit) or None
    return build


_BUILDERS: Mapping[str, Callable[[_Call], str | None]] = {
    "browser_exec": _browser_exec, "delegate_task": _delegate, "process_manage": _process, "todo_list": _todo,
    "terminal": _shell("command"), "execute_code": _shell("code"), "read_file": _read_file, "memory": _memory,
    "send_message": _send_message, "skill_view": _skill_view, "clarify": _clarify, "session_search": _session_search,
    "tool_call": _bridge("tool_call"), "tool_search": _bridge("tool_search"), "tool_describe": _bridge("tool_describe"),
}


def _primary(tool: str, c: _Call) -> str | None:
    key = PRIMARY.get(tool) or next((k for k in _FALLBACK_KEYS if k in c.args), None)
    if not key or key not in c.args:
        return None
    value = c.args[key]
    text = _flat(str((value[0] if value else "") if isinstance(value, list) else value))
    return cut(text, c.limit) if text else None


def shown_args(tool: str, args: Args) -> Args:
    """*args* as a progress line, a log or a callback may show them: text a browser types masked."""
    from hermes.core.redact import Mode, Redactor, RedactPolicy

    if tool == "browser_type" and isinstance(args.get("text"), str):
        return {**args, "text": str(Redactor(RedactPolicy(enabled=True)).redact(args["text"], Mode(force=True)))}
    if tool == "browser_exec" and isinstance(args.get("code"), str):
        masked = mask_typed(args["code"])
        return {**args, "code": str(Redactor(RedactPolicy(enabled=True)).redact(masked, Mode(force=True)))}
    return args


def preview(tool: str, args: Args | None, limit: int = 0, *, t: Strings = english, friendly: bool = True) -> str | None:
    """A few words for a call of *tool* with *args*: the command, the file, the query. *limit* caps
    the length (0: none), *t* gives the user's language, *friendly* is `display.friendly_tool_labels`.
    None when there is nothing to show; never raises."""
    if not args or not isinstance(args, Mapping):
        return None
    try:
        call = _Call(shown_args(tool, args), max(int(limit), 0), t, friendly)
        build = _BUILDERS.get(tool)
        return build(call) if build is not None else _primary(tool, call)
    except Exception:  # a malformed argument costs the preview, never the call
        return None


# --- labels for bridged and MCP calls ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ToolLabel:
    """What a tool line names instead of a bare tool name: `GitHub · create issue`."""

    kind: str           # tool | mcp | connector
    app: str
    action: str
    emoji: str
    name: str
    preview: str = ""

    @property
    def text(self) -> str:
        return f"{self.app} · {self.action}" if self.action else self.app

    def as_payload(self) -> dict[str, str]:
        return {"kind": self.kind, "app": self.app, "action": self.action, "emoji": self.emoji, "text": self.text,
                "name": self.name, "preview": self.preview}


def app_title(slug: str) -> str:
    key = (slug or "").strip()
    if known := _APP_TITLES.get(key.lower()):
        return known
    words = key.replace("-", " ").replace("_", " ").split()
    return " ".join(w[:1].upper() + w[1:] for w in words) or key


def _action(tool: str, app: str = "") -> str:
    text = (tool or "").strip()
    prefix = f"{app.replace('-', '_').upper()}_"
    if app and text.upper().startswith(prefix):
        text = text[len(prefix):]
    return " ".join(text.replace("-", " ").replace("_", " ").split()).lower()


def _label(name: str, arguments: Any, t: Strings, limit: int, friendly: bool) -> ToolLabel | None:
    if not isinstance(name, str) or not name.strip():
        return None
    shown = preview(name, arguments, limit, t=t, friendly=friendly) if isinstance(arguments, Mapping) else None
    parts = name.split("__", 2)
    if len(parts) == 3 and parts[0] == "connectors" and parts[1] and parts[2]:
        action = _action(parts[2], parts[1])
        alias = arguments.get("connector_alias") if isinstance(arguments, Mapping) else None
        if isinstance(alias, str) and alias.strip():
            action = f"{action} ({alias.strip()})"
        return ToolLabel("connector", app_title(parts[1]), action, "🔗", name, shown or "")
    if name.startswith(_MCP_PREFIX):
        server, _, tool = name[len(_MCP_PREFIX):].partition("__")
        if tool:
            return ToolLabel("mcp", app_title(server), _action(tool), "🔌", name, shown or "")
    verb = t(f"display.verb.{name}") if friendly and f"display.verb.{name}" in ENGLISH else ""
    return ToolLabel("tool", verb or app_title(name), "", emoji(name), name, shown or "")


def _bridge_labels(tool: str, args: Args) -> list[ToolLabel]:
    if tool == "tool_search":
        queries = args.get("queries")
        queries = [queries] if isinstance(queries, str) else queries
        first = next((str(q) for q in queries if str(q or "").strip()), "") if isinstance(queries, list) else ""
        return [ToolLabel("tool", "Searching tools", first, "🔎", tool)]
    names = args.get("names")
    names = [names] if isinstance(names, str) else names
    count = len(names) if isinstance(names, list) else 0
    return [ToolLabel("tool", "Reading tool details", f"{count} tool" if count == 1 else f"{count} tools", "📖", tool)]


def labels(tool: str, args: Any, limit: int = 0, *, t: Strings = english, friendly: bool = True) -> list[ToolLabel]:
    """The labels a call shows: one per call a `tool_call` carries, one for a tool search or
    describe, one for an MCP or connector tool; none for a stock tool called directly. *limit*
    caps each label's argument preview."""
    args = args if isinstance(args, Mapping) else {}
    if tool in ("tool_search", "tool_describe"):
        return _bridge_labels(tool, args)
    if tool != "tool_call":
        found = _label(tool, args, t, limit, friendly)
        return [found] if found is not None and found.kind != "tool" else []
    entries = args.get("calls")
    entries = entries if isinstance(entries, list) else [args]
    out = []
    for entry in entries:
        entry = entry if isinstance(entry, Mapping) else {}
        arguments, name = entry.get("arguments"), entry.get("name")
        found = _label(name, arguments, t, limit, friendly) if isinstance(name, str) else None
        out.append(found if found is not None else ToolLabel(
            "tool", "Unnamed call", "", DEFAULT_EMOJI, "", preview("", arguments, limit, t=t, friendly=friendly) or ""))
    return out
