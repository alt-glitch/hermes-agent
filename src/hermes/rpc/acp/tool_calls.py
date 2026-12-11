"""How a tool call looks in the editor: its kind, its title, what its card shows while it runs and
after it finishes, and the plan panel a `todo` result fills.

Each function returns the update of one `session/update` notification, as the SDK's schema types.
The kinds, titles and texts are what an editor showed for these tools before; how a finished card
reads its result is `tool_results`.
"""

import json
from pathlib import PurePath
from typing import Any

from acp.schema import (
    AgentPlanUpdate,
    ContentToolCallContent,
    PlanEntry,
    PlanEntryStatus,
    TextContentBlock,
    ToolCallLocation,
    ToolCallProgress,
    ToolCallStart,
    ToolKind,
)

from hermes.rpc.acp import tool_results

type Json = Any
type Args = dict[str, Any]

KINDS: dict[str, ToolKind] = {
    name: kind
    for kind, names in {
        "read": ("read_file", "skill_view", "skills_list", "browser_snapshot", "browser_vision", "browser_get_images",
                 "vision_analyze"),
        "edit": ("write_file", "patch", "skill_manage"),
        "search": ("search_files",),
        "execute": ("terminal", "process", "execute_code", "browser_click", "browser_type", "browser_scroll",
                    "browser_press", "browser_back", "delegate_task", "image_generate", "text_to_speech"),
        "fetch": ("web_search", "web_extract", "browser_navigate"),
        "think": ("_thinking",),
    }.items()
    for name in names
}

# Tools whose results are rendered here rather than echoed raw (`rawOutput` is left out for them).
POLISHED = frozenset({
    "todo", "memory", "session_search", "delegate_task", "read_file", "write_file", "patch", "search_files",
    "terminal", "process", "execute_code", "skill_view", "skills_list", "skill_manage", "web_search", "web_extract",
    "browser_navigate", "browser_click", "browser_type", "browser_press", "browser_scroll", "browser_back",
    "browser_snapshot", "browser_console", "browser_get_images", "browser_vision", "vision_analyze",
    "image_generate", "text_to_speech", "cronjob", "send_message", "clarify", "discord", "discord_admin",
    "kanban_create", "kanban_show", "kanban_comment", "kanban_complete", "kanban_block", "kanban_request_review",
    "kanban_request_changes", "kanban_link", "kanban_heartbeat",
})

_PRIMARY = {"terminal": "command", "web_search": "query", "web_extract": "urls", "read_file": "path",
            "write_file": "path", "patch": "path", "search_files": "pattern", "browser_navigate": "url",
            "browser_click": "ref", "browser_type": "text", "image_generate": "prompt", "text_to_speech": "text",
            "vision_analyze": "question", "skill_view": "name", "skills_list": "category", "execute_code": "code",
            "delegate_task": "goal", "skill_manage": "name"}
_FALLBACK_KEYS = ("query", "text", "command", "path", "name", "prompt", "code", "goal")
_PLAN_STATUS: dict[str, PlanEntryStatus] = {"pending": "pending", "in_progress": "in_progress", "completed": "completed", "cancelled": "completed"}


def kind_of(name: str) -> ToolKind:
    return KINDS.get(name, "other")


def arguments_of(raw: str) -> Args:
    """The model's argument text as an object; text that is not one is kept under `raw`."""
    try:
        value = json.loads(raw) if raw.strip() else {}
    except ValueError:
        return {"raw": raw}
    return value if isinstance(value, dict) else {}


def text_content(text: str) -> ContentToolCallContent:
    return ContentToolCallContent(type="content", content=TextContentBlock(type="text", text=text))


def started(call: str, name: str, args: Args) -> ToolCallStart:
    body = _start_text(name, args)
    return ToolCallStart(session_update="tool_call", tool_call_id=call, title=title(name, args), kind=kind_of(name),
                         content=[text_content(body)] if body is not None else None, locations=_locations(args),
                         raw_input=args if name not in POLISHED and name not in _STARTS and args else None)


def finished(call: str, name: str, result: str | None, args: Args, *, is_error: bool) -> ToolCallProgress:
    data, polished = _json(result), name in POLISHED
    failed = is_error or tool_results.failed(result, data, name, polished=polished)
    content: list[ContentToolCallContent] | None = None
    if name == "web_extract":
        errors = tool_results.web_extract_errors(data)
        if errors:
            content = [text_content(errors)]
    else:
        text = tool_results.text(name, result, data, args, polished=polished)
        content = [text_content(text if text else _truncate(result or ""))]
    raw = result if name not in POLISHED and not isinstance(data, (dict, list)) and result is not None else None
    return ToolCallProgress(session_update="tool_call_update", tool_call_id=call, kind=kind_of(name),
                            status="failed" if failed else "completed", content=content, raw_output=raw)


def progress(call: str, text: str) -> ToolCallProgress:
    return ToolCallProgress(session_update="tool_call_update", tool_call_id=call, status="in_progress",
                            content=[text_content(text)])


def abandoned(call: str, name: str) -> ToolCallProgress:
    """A call the turn ended without a result for (stopped, blocked, denied): its card must not spin."""
    return ToolCallProgress(
        session_update="tool_call_update", tool_call_id=call, kind=kind_of(name), status="failed",
        content=[text_content("This tool call ended without a result (blocked, denied, or interrupted).")])


def plan(result: str | None) -> AgentPlanUpdate | None:
    """A `todo` result as the editor's native plan panel."""
    data = _json(result)
    if not isinstance(data, dict) or not isinstance(data.get("todos"), list):
        return None
    entries = []
    for item in data["todos"]:
        if not isinstance(item, dict) or not (content := str(item.get("content") or item.get("id") or "").strip()):
            continue
        status = str(item.get("status") or "pending").strip()
        entries.append(PlanEntry(content=f"[cancelled] {content}" if status == "cancelled" else content,
                                 priority="medium", status=_PLAN_STATUS.get(status, "pending")))
    return AgentPlanUpdate(session_update="plan", entries=entries)


# Titles.


def title(name: str, args: Args) -> str:
    preview = _preview(name, args)
    return f"{name}: {_clip(preview, 80)}" if preview else name


def _preview(name: str, args: Args) -> str | None:
    if not args:
        return None
    if name == "read_file":
        path = args.get("path") or args.get("file") or args.get("filepath")
        if path is None:
            return None
        offset, limit = args.get("offset"), args.get("limit")
        lines = "" if not isinstance(offset, int) or offset <= 0 else (
            f"L{offset}-{offset + limit - 1}" if isinstance(limit, int) and limit > 1 else f"L{offset}")
        return f"{PurePath(str(path).replace(chr(92), '/')).name or path} {lines}".strip()
    if name == "memory":
        return _memory_preview(args)
    if name == "session_search":
        query = _oneline(str(args.get("query", "")))
        return f'recall: "{query[:25]}{"..." if len(query) > 25 else ""}"'
    if name == "delegate_task" and isinstance(tasks := args.get("tasks"), list) and tasks:
        goals = [_clip(_oneline(str(t.get("goal"))) or "?", 40) for t in tasks if isinstance(t, dict)]
        return f"{len(goals)} tasks: {' | '.join(goals)}" if goals else f"{len(tasks)} parallel tasks"
    key = _PRIMARY.get(name) or next((k for k in _FALLBACK_KEYS if k in args), None)
    if key is None or key not in args:
        return None
    value = args[key]
    return _oneline(str((value[0] if value else "") if isinstance(value, list) else value)) or None


def _memory_preview(args: Args) -> str:
    action, target = args.get("action", ""), args.get("target", "")
    if action == "add":
        text = _oneline(str(args.get("content") or args.get("new_text") or ""))
        return f'+{target}: "{text[:25]}{"..." if len(text) > 25 else ""}"'
    if action in ("replace", "patch", "remove"):
        old = _oneline(str(args.get("old_text") or "")) or "?"
        return f'{"-" if action == "remove" else "~"}{target}: "{old[:20]}"'
    return str(action)


# What a running card shows.


def _start_text(name: str, args: Args) -> str | None:
    build = _STARTS.get(name)
    if build is not None:
        return build(args)
    if name in _NO_START_CONTENT or not args:
        return None
    return _truncate(_pretty(args), 1200) if name in POLISHED else _pretty(args)


def _todo_start(args: Args) -> str:
    items = args.get("todos")
    if not isinstance(items, list):
        return "Reading todo list"
    lines = ["Updating todo list", ""]
    lines += [f"- {i.get('status', 'pending')}: {i.get('content', i.get('id', ''))}" for i in items[:8]
              if isinstance(i, dict)]
    return "\n".join(lines + ([f"... {len(items) - 8} more"] if len(items) > 8 else []))


def _search_start(args: Args) -> str:
    where = f" in {args['path']}" if args.get("path") else ""
    return f"Searching for '{args.get('pattern', '')}' ({args.get('target', 'content')}){where}"


def _memory_start(args: Args) -> str:
    preview = _arg(args, "content", "old_text")
    return (f"Memory {_arg(args, 'action') or 'manage'} ({_arg(args, 'target') or 'memory'})"
            + (f"\nPreview: {_truncate(preview, 500)}" if preview else ""))


def _code_start(args: Args) -> str:
    code = _arg(args, "code")
    if not code:
        return "Running Python helper script"
    shown = code[:1200] + (f"\n... ({len(code)} chars total, truncated)" if len(code) > 1200 else "")
    return f"Running Python helper script:\n\n```python\n{shown}\n```"


def _delegate_start(args: Args) -> str:
    tasks = args.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        goal = _truncate(_arg(args, "goal"), 800)
        return f"Delegating task:\n{goal}" if goal else "Delegating task"
    lines = [f"Delegating {len(tasks)} tasks", ""]
    for number, task in enumerate(tasks[:8], 1):
        if isinstance(task, dict):
            role = _arg(task, "role")
            lines.append(f"{number}. {_truncate(_arg(task, 'goal'), 160)}" + (f" ({role})" if role else ""))
    return "\n".join(lines + ([f"... {len(tasks) - 8} more"] if len(tasks) > 8 else []))


def _v4a(args: Args) -> bool:
    """Whether a `patch` call carries a V4A body rather than a replace (`mode` breaks a tie)."""
    body = args.get("patch")
    v4a = isinstance(body, str) and bool(body.strip())
    replace = bool(args.get("path")) or bool(args.get("old_string"))
    return v4a and (not replace or args.get("mode") == "patch")


_STARTS = {
    "terminal": lambda a: f"$ {a.get('command', '')}",
    "write_file": lambda a: (f"Preparing write to {a['path']}. Approval prompt shows the diff." if a.get("path")
                             else "Preparing file write. Approval prompt shows the diff."),
    "patch": lambda a: f"Preparing {'V4A' if _v4a(a) else 'replace'} edit for {a.get('path') or 'patch input'}. "
    "Approval prompt shows the diff.",
    "search_files": _search_start,
    "todo": _todo_start,
    "skill_view": lambda a: f"Loading skill '{_arg(a, 'name') or '?'}' ({_arg(a, 'file_path') or 'SKILL.md'})",
    "execute_code": _code_start,
    "web_search": lambda a: f"Searching the web for: {q}" if (q := _arg(a, "query")) else "Searching the web",
    "session_search": lambda a: f"Searching past sessions for: {q}" if (q := _arg(a, "query"))
    else "Loading recent sessions",
    "memory": _memory_start,
    "delegate_task": _delegate_start,
}
# The title and location already say what these read; an empty Output section would only add noise.
_NO_START_CONTENT = frozenset({"read_file", "web_extract"})


def _locations(args: Args) -> list[ToolCallLocation]:
    path = args.get("path")
    if not path:
        return []
    line = args.get("offset") or args.get("line")
    return [ToolCallLocation(path=str(path), line=line if isinstance(line, int) and line else None)]


# Small text helpers.


def _json(text: str | None) -> Json:
    """Decode a result; a tool may append a hint after its JSON, so the first value is enough."""
    if not isinstance(text, str):
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return json.JSONDecoder().raw_decode(text.lstrip())[0]
    except ValueError:
        return None


def _pretty(args: Args) -> str:
    return json.dumps(args, indent=2, default=str)


def _arg(args: Args, *keys: str) -> str:
    return str(next((args[k] for k in keys if args.get(k)), "")).strip()


def _oneline(text: str) -> str:
    return " ".join(text.split())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 3] + "..."


_truncate = tool_results.truncate
