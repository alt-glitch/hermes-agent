"""Tool-progress lines, in `main`'s words (`gateway/run_turn_progress.py`, `locales/en.yaml`
`gateway.progress.*` and `display.verb.*`).

A line names the tool and what it acts on: `💻 Running ls -la` with friendly labels, else
`⚙️ my_tool: "preview"`, `⚙️ my_tool...` with nothing to preview, and in verbose mode
`⚙️ my_tool(['a', 'b'])` followed by the arguments. A terminal command shows as a code block
under its head line (the head dropped for back-to-back commands). The same line twice in a row
counts up as ` (\u00d7N)` (a multiplication sign) instead.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

DEFAULT_EMOJI = "⚙️"
# Each tool's registry emoji in `main`.
EMOJI: Mapping[str, str] = {
    "web_search": "🔍", "web_extract": "📄", "execute_code": "🐍", "todo_list": "📋", "session_search": "🔍",
    "process_manage": "⚙️", "cronjob_manage": "⏰", "image_generate": "🎨", "browser_exec": "🌐",
    "memory": "🧠", "delegate_task": "🔀", "terminal": "💻", "text_to_speech": "🔊", "clarify": "❓",
    "skills_list": "📚", "skill_view": "📚", "skill_manage": "📝", "vision_analyze": "👁️",
    "manage_connections": "🔗", "read_file": "📖", "write_file": "✍️", "patch": "🔧", "search_files": "🔎",
    "video_generate": "🎬", "video_analyze": "🎬", "browser_cdp": "🧪",
}
VERBS: Mapping[str, str] = {
    "web_search": "Searching the web", "web_extract": "Reading", "browser_navigate": "Browsing",
    "browser_click": "Clicking", "browser_type": "Typing", "read_file": "Reading", "write_file": "Writing",
    "patch": "Editing", "search_files": "Searching files", "terminal": "Running", "execute_code": "Running code",
    "image_generate": "Generating image", "video_generate": "Generating video", "text_to_speech": "Generating speech",
    "vision_analyze": "Looking at the image", "session_search": "Searching past sessions",
    "skill_view": "Reading skill", "skills_list": "Listing skills", "skill_manage": "Updating skill",
    "delegate_task": "Delegating", "cronjob_manage": "Scheduling", "clarify": "Asking", "memory": "Updating memory",
    "todo_list": "Updating tasks",
}
_NO_PREVIEW = frozenset({"skills_list", "session_search"})
_FOR = frozenset({"web_search", "search_files"})
PRIMARY: Mapping[str, str] = {
    "terminal": "command", "web_search": "query", "web_extract": "urls", "read_file": "path", "write_file": "path",
    "patch": "path", "search_files": "pattern", "browser_navigate": "url", "browser_click": "ref",
    "browser_type": "text", "image_generate": "prompt", "text_to_speech": "text", "vision_analyze": "question",
    "skill_view": "name", "skills_list": "category", "cronjob_manage": "action", "execute_code": "code",
    "browser_exec": "code", "delegate_task": "goal", "skill_manage": "name",
}
_FALLBACK_KEYS = ("query", "text", "command", "path", "name", "prompt", "code", "goal")


def _trunc(text: str, limit: int) -> str:
    return text if limit <= 0 or len(text) <= limit else text[: max(0, limit - 3)] + "..."[: limit]


def preview(tool: str, args: Mapping[str, Any], limit: int) -> str | None:
    key = PRIMARY.get(tool) or next((k for k in _FALLBACK_KEYS if k in args), None)
    if key is None or key not in args:
        return None
    value = args[key]
    text = " ".join(str((value[0] if value else "") if isinstance(value, list) else value).split())
    return _trunc(text, limit) if text else None


def parse_arguments(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


@dataclass(slots=True)
class Lines:
    """One turn's progress: the lines so far and what the next line is compared with."""

    mode: str                     # new | all | verbose
    limit: int
    lines: list[str] = field(default_factory=list)
    last_tool: str | None = None
    last_line: str | None = None
    repeats: int = 0
    terminal_block: bool = False

    def add(self, tool: str, args: Mapping[str, Any]) -> bool:
        """Record a call; True when the visible text changed."""
        if self.mode == "new" and tool == self.last_tool:
            return False
        self.last_tool = tool
        line = self._line(tool, args)
        if line == self.last_line and self.lines:
            self.repeats += 1
            self.lines[-1] = f"{line} (\u00d7{self.repeats + 1})"
            return True
        self.last_line, self.repeats = line, 0
        self.lines.append(line)
        return True

    def text(self) -> str:
        return "\n".join(self.lines)

    def _line(self, tool: str, args: Mapping[str, Any]) -> str:
        emoji = EMOJI.get(tool, DEFAULT_EMOJI)
        command = args.get("command")
        if tool == "terminal" and isinstance(command, str) and command.strip():
            head = "" if self.terminal_block else f"{emoji} {tool}\n"
            self.terminal_block = True
            full = command.rstrip()
            if self.mode != "verbose":
                lines = full.splitlines()
                first = lines[0] if lines else full
                cap = self.limit or 40
                full = first[: cap - 3] + "..." if len(first) > cap else first + (" ..." if len(lines) > 1 else "")
            return f"{head}```\n{full}\n```"
        self.terminal_block = False
        if self.mode == "verbose" and args:
            shown = json.dumps(dict(args), ensure_ascii=False, indent=2)
            return f"{emoji} {tool}({list(args)})\n{_trunc(shown, self.limit)}"
        seen = preview(tool, args, self.limit or 40)
        if not seen:
            return f"{emoji} {tool}..."
        verb = VERBS.get(tool)
        if verb is None:
            return f'{emoji} {tool}: "{seen}"'
        return f"{emoji} {verb}" if tool in _NO_PREVIEW else f"{emoji} {verb}{' for ' if tool in _FOR else ' '}{seen}"
