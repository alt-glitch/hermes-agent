"""What a finished tool call leaves in the transcript: one row per call (emoji, verb, detail, and
the failure it ended with), and the turn's tally that the footer sums up (`ran 2 commands`).

Rows are built from the call's arguments and the result text the model was told, so a row says
what was done in the user's terms (`$ pytest -q`, `Read calc.py`) rather than echoing JSON.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

Strings = Callable[..., str]

# The emoji a tool shows when it has no row of its own (main's registry emoji per tool).
EMOJI: Mapping[str, str] = {
    "web_search": "🔍", "web_extract": "📄", "execute_code": "🐍", "todo_list": "📋", "session_search": "🔍",
    "process_manage": "⚙️", "cronjob_manage": "⏰", "image_generate": "🎨", "browser_exec": "🌐",
    "memory": "🧠", "delegate_task": "🔀", "terminal": "💻", "text_to_speech": "🔊", "clarify": "❓",
    "skills_list": "📚", "skill_view": "📚", "skill_manage": "📝", "vision_analyze": "👁️",
    "manage_connections": "🔗", "read_file": "📖", "write_file": "✍️", "patch": "🔧", "search_files": "🔎",
    "video_generate": "🎬", "video_analyze": "🎬", "browser_cdp": "🧪",
}
DEFAULT_EMOJI = "⚡"

# The footer's tally: tool -> (verb, plural noun); other tools count as "called N tools".
_TALLY: Mapping[str, tuple[str, str]] = {
    "write_file": ("edited", "files"), "patch": ("edited", "files"), "read_file": ("read", "files"),
    "web_extract": ("read", "pages"), "terminal": ("ran", "commands"), "execute_code": ("ran", "scripts"),
    "search_files": ("searched", "paths"), "web_search": ("searched the web", "times"),
    "session_search": ("searched sessions", "times"), "browser_navigate": ("browsed", "pages"),
    "skill_view": ("read", "skills"), "skill_manage": ("updated", "skills"),
    "skills_list": ("listed skills", "times"), "todo_list": ("updated", "task lists"),
    "delegate_task": ("delegated", "tasks"), "memory": ("updated", "memories"),
}
_VERB_FIRST = ("edited", "read", "ran")
_MIN_TOOLLESS_SECONDS = 2.0
_MAX_SEGMENTS = 4
_ERROR_CAP, _DEGRADED_CAP = 48, 200


@dataclass(frozen=True, slots=True)
class Row:
    """One printed row. `failure` is None when the call succeeded, else its suffix (may be '')."""

    emoji: str
    verb: str
    detail: str
    failure: str | None = None


# -- shell commands --------------------------------------------------------------------------------

_SILENT_HEADS = {"cd", "pushd", "popd", "export", "set", "unset", "source", ".", "true", "false", ":"}
_PIPE_TAILS = {"head", "tail", "wc", "sort", "uniq"}


def _scan(text: str) -> Iterator[tuple[int, str, bool]]:
    """Each character with whether it sits inside quotes (a quote closes unless escaped)."""
    quote = ""
    for i, ch in enumerate(text):
        if quote:
            yield i, ch, True
            if ch == quote and text[i - 1:i] != "\\":
                quote = ""
        elif ch in "'\"":
            quote = ch
            yield i, ch, True
        else:
            yield i, ch, False


def _words(segment: str) -> list[str]:
    words: list[list[str]] = [[]]
    for _, ch, quoted in _scan(segment):
        if not quoted and ch.isspace():
            words.append([])
        else:
            words[-1].append(ch)
    return ["".join(w) for w in words if w]


def _segments(command: str) -> list[str]:
    """Split on unquoted `&&`, `||`, `;` and newlines; drop a `| head`-style tail from each."""
    parts: list[list[str]] = [[]]
    skip = False
    for i, ch, quoted in _scan(command):
        if skip:
            skip = False
        elif not quoted and command.startswith(("&&", "||"), i):
            parts.append([])
            skip = True
        elif not quoted and ch in ";\n":
            parts.append([])
        else:
            parts[-1].append(ch)
    out = []
    for part in parts:
        words = _words("".join(part).strip())
        for i, word in enumerate(words):
            if word == "|" and i + 1 < len(words) and words[i + 1].rsplit("/", 1)[-1] in _PIPE_TAILS:
                words = words[:i]
                break
        if text := " ".join(words).strip():
            out.append(text)
    return out


def _without_redirects(segment: str) -> str:
    words, out, i = _words(segment), [], 0
    while i < len(words):
        if re.fullmatch(r"\d*(?:>>?|<)", words[i]):
            i += 2
            continue
        if not re.fullmatch(r"\d*(?:>&|<&)\d+", words[i]):
            out.append(words[i])
        i += 1
    return " ".join(out).strip()


def _head(segment: str) -> str:
    words = _words(segment)
    while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
        words.pop(0)
    return words[0].rsplit("/", 1)[-1] if words else ""


def _boundary_echo(segment: str) -> bool:
    words = _words(segment)
    return bool(words) and words[0].rsplit("/", 1)[-1] == "echo" and bool(
        re.search(r"-{2,}|_exit=|(?:^|\s|=)\$[?{]|PIPESTATUS", " ".join(words[1:])))


def summarize_shell(command: str, t: Strings) -> str:
    """`cd src && pytest -q 2>&1 | tail -5` -> `pytest -q`; more real commands add `+ N commands`."""
    original = " ".join(command.split())
    if not original:
        return ""
    segments = _segments(original)
    if len(segments) <= 1:
        return _without_redirects(segments[0] if segments else original) or original
    core = [cleaned for cleaned in map(_without_redirects, segments)
            if cleaned and _head(cleaned) not in _SILENT_HEADS and not _boundary_echo(cleaned)]
    if not core:
        return original
    if len(core) == 1:
        return core[0]
    key = "display.preview.shell_plus_one" if len(core) == 2 else "display.preview.shell_plus_many"
    return t(key, first=core[0], count=len(core) - 1)


# -- rows ------------------------------------------------------------------------------------------

def _oneline(value: object) -> str:
    return " ".join(str(value).split())


def _clip(text: str, limit: int) -> str:
    if not limit or len(text) <= limit:
        return text
    return "." * limit if limit <= 3 else text[:limit - 3] + "..."


def _read_label(args: Mapping[str, Any]) -> str:
    path = args.get("path") or args.get("file") or args.get("filepath")
    if path is None:
        return ""
    name = PurePosixPath(str(path).replace("\\", "/")).name or str(path)
    offset, limit = args.get("offset"), args.get("limit")
    lines = ""
    if isinstance(offset, int) and offset > 0:
        lines = f"L{offset}-{offset + limit - 1}" if isinstance(limit, int) and limit > 1 else f"L{offset}"
    return f"{name} {lines}".strip()


def _first_op(args: Mapping[str, Any], t: Strings) -> tuple[Mapping[str, Any], str]:
    ops = args.get("operations")
    if not isinstance(ops, list) or not ops:
        return args, ""
    first = ops[0] if isinstance(ops[0], Mapping) else {}
    return first, (f" ({t('cli.shared.n_more', count=len(ops) - 1)})" if len(ops) > 1 else "")


def _memory(args: Mapping[str, Any], t: Strings, cap: int) -> str:
    op, more = _first_op(args, t)
    action, target = op.get("action", "?"), args.get("target", "")
    if action == "add":
        return f'+{target}: "{_clip(str(op.get("content") or op.get("new_text") or ""), cap)}"{more}'
    if action in ("replace", "patch", "remove"):
        old = op.get("old_text") or t("display.preview.missing_old_text")
        return f'{"-" if action == "remove" else "~"}{target}: "{_clip(str(old), cap)}"{more}'
    return str(action)


def _todo(args: Mapping[str, Any], content: str, t: Strings) -> str:
    try:
        summary = json.loads(content).get("summary", {})
        total, done = int(summary.get("total", 0)), int(summary.get("completed", 0))
    except (ValueError, AttributeError, TypeError):
        total = done = 0
    todos = args.get("todos")
    if todos is None:
        return t("display.cute.todo_progress", done=done, total=total) if total > 0 else t("display.cute.todo_reading")
    count = len(todos) if isinstance(todos, list) else 0
    if args.get("merge", False):
        return (t("display.cute.todo_update_progress", done=done, total=total) if total > 0 and done > 0
                else t("display.cute.todo_update_count", count=count))
    return t("display.cute.todo_progress", done=done, total=total) if total > 0 and done > 0 \
        else t("display.cute.todo_count", count=count)


def _goals(tasks: list[Any], per_goal: int) -> list[str]:
    return [_clip(_oneline("?" if task.get("goal") is None else task.get("goal")) or "?", per_goal)
            for task in tasks if isinstance(task, Mapping)]


def _delegate(args: Mapping[str, Any], t: Strings, cap: int) -> str:
    action = str(args.get("action") or "").strip().lower()
    if action in ("list", "steer", "stop"):
        return _clip(f"{action} {str(args.get('subagent_id') or '').strip()}".strip(), cap)
    tasks = args.get("tasks")
    if tasks and isinstance(tasks, list):
        goals = _goals(tasks, 30)
        joined = _clip(" | ".join(goals) if goals else t("display.cute.delegate_parallel"), cap)
        return f"{len(goals) or len(tasks)}x: {joined}"
    return _clip(str(args.get("goal", "")), cap)


def _browser_label(args: Mapping[str, Any]) -> str | None:
    first = str(args.get("code", "") or "").strip().split("\n", 1)[0].strip()
    label = first.lstrip("#").strip() if first.startswith("#") else ""
    return (label[:79] + "…" if len(label) > 80 else label) or None


def _domain(url: str) -> str:
    return url.replace("https://", "").replace("http://", "").split("/")[0]


def _dedicated(name: str, a: Mapping[str, Any], content: str, t: Strings, cap: int) -> tuple[str, str, str] | None:
    """(emoji, verb key, detail) for the tools with a row of their own, else None."""
    if name == "terminal":
        return "💻", "terminal", _clip(summarize_shell(str(a.get("command", "")), t), cap)
    if name == "read_file":
        return "📖", "read", _clip(_read_label(a) or str(a.get("path", "")), cap)
    if name in ("write_file", "patch"):
        path = str(a.get("path", ""))
        path = path if not cap or len(path) <= cap else "..." + path[-(cap - 3):]
        return ("✍️ ", "write", path) if name == "write_file" else ("🔧", "patch", path)
    if name == "search_files":
        return "🔎", "find" if a.get("target", "content") == "files" else "grep", _clip(str(a.get("pattern", "")), cap)
    if name == "web_search":
        return "🔍", "search", _clip(str(a.get("query", "")), cap)
    if name == "web_extract":
        urls = a.get("urls", [])
        url = str(urls[0] if isinstance(urls, list) and urls else urls or "")
        extra = f" +{len(urls) - 1}" if isinstance(urls, list) and len(urls) > 1 else ""
        return "📄", "fetch", f"{_clip(_domain(url), cap)}{extra}" if url else t("display.cute.fetch_pages")
    if name == "session_search":
        return "🔍", "recall", f'"{_clip(str(a.get("query", "")), cap)}"'
    if name == "todo_list":
        return "📋", "plan", _todo(a, content, t)
    if name == "memory":
        return "🧠", "memory", _memory(a, t, cap)
    if name == "skills_list":
        return "📚", "skills", t("display.cute.skills_list", category=a.get("category") or t("display.cute.skills_all"))
    if name == "skill_view":
        label, file_path = str(a.get("name", "")), a.get("file_path")
        label = (f"{label} → {file_path}" if label else str(file_path)) if file_path else label
        return "📚", "skill", _clip(label, cap)
    if name == "image_generate":
        return "🎨", "create", _clip(str(a.get("prompt", "")), cap)
    if name == "vision_analyze":
        return "👁️ ", "vision", _clip(str(a.get("question", "")), cap)
    if name == "execute_code":
        code = str(a.get("code", "")).strip()
        return "🐍", "exec", _clip(code.split("\n")[0] if code else "", cap)
    if name == "browser_exec":
        label = _browser_label(a)
        return "🌐", "browser", _clip(_oneline(a.get("code", "") or ""), cap) if label is None else label
    if name == "delegate_task":
        return "🔀", "delegate", _delegate(a, t, cap)
    if name == "process_manage":
        action, sid = a.get("action", "?"), str(a.get("session_id", ""))[:12]
        return "⚙️ ", "proc", t("display.cute.process_list") if action == "list" else f"{action} {sid}"
    return None


_PRIMARY = {"text_to_speech": "text", "cronjob_manage": "action", "skill_manage": "name",
            "browser_navigate": "url", "browser_click": "ref", "browser_type": "text"}
_FALLBACK_KEYS = ("query", "text", "command", "path", "name", "prompt", "code", "goal")


def _fallback_detail(name: str, a: Mapping[str, Any], cap: int) -> str:
    if name == "clarify":
        questions = a.get("questions")
        first = questions[0] if isinstance(questions, list) and questions else None
        return _clip(_oneline(first.get("question") or ""), cap) if isinstance(first, Mapping) else ""
    key = _PRIMARY.get(name) or next((k for k in _FALLBACK_KEYS if k in a), None)
    if not key or key not in a:
        return ""
    value = a[key]
    return _clip(_oneline((value[0] if value else "") if isinstance(value, list) else value), cap)


def _trim_error(message: str, t: Strings) -> str:
    message = message.strip()
    if "File not found:" in message:
        tail = message.partition("File not found:")[2].strip()
        if "/" in tail:
            message = t("display.failure.file_not_found", name=tail.rsplit("/", 1)[-1])
    return _clip(message, _ERROR_CAP)


def failure(name: str, content: str, failed: bool, t: Strings) -> str | None:
    """The suffix a failed call shows (` [exit 1]`), '' for a failure with nothing to say, None when
    the call succeeded."""
    try:
        data = json.loads(content.strip()) if content.strip().startswith("{") else None
    except ValueError:
        data = None
    if isinstance(data, dict) and data.get("user_summary"):
        return f" [{_clip(str(data['user_summary']), _DEGRADED_CAP)}]"
    if name == "terminal" and isinstance(data, dict):
        code = data.get("exit_code")
        if code not in (None, 0):
            if data.get("status") == "degraded":
                reason = str(data.get("reason") or data.get("error")
                             or t("display.failure.terminal_backend_unavailable"))
                hint = str(data.get("retry_hint") or "").strip()
                return f" [{_clip(f'{reason.strip()} — {hint}' if hint else reason.strip(), _DEGRADED_CAP)}]"
            error = data.get("error")
            return f" [{_trim_error(str(error), t)}]" if error else t("display.failure.exit_code", code=code)
    elif isinstance(data, dict):
        error = data.get("error") or data.get("message")
        if error and (data.get("success") is False or "error" in data):
            if name == "memory" and "exceed the limit" in str(data.get("error", "")):
                return t("display.failure.memory_full")
            return f" [{_trim_error(str(error), t)}]"
        if str(data.get("status", "")).lower() in ("failed", "error"):
            return f" [{_trim_error(str(data.get('status')), t)}]"
    return "" if failed else None


def rows(name: str, arguments: str, content: str, failed: bool, t: Strings, *, cap: int = 0,
         emojis: Mapping[str, str] | None = None) -> list[Row]:
    """The row a finished call leaves; *failed* is how the call itself ended, *cap* the preview length
    (`display.tool_preview_length`, 0 for none) and *emojis* the skin's overrides."""
    try:
        args = json.loads(arguments or "{}")
    except ValueError:
        args = {}
    args = args if isinstance(args, dict) else {}
    suffix = failure(name, content, failed, t)
    found = _dedicated(name, args, content, t, cap)
    if found is not None:
        emoji, verb, detail = found
        return [Row(emoji.strip(), t(f"display.cute.verb.{verb}"), detail, suffix)]
    emoji = (emojis or {}).get(name) or EMOJI.get(name, DEFAULT_EMOJI)
    return [Row(emoji, name, _fallback_detail(name, args, cap), suffix)]


# -- the turn's tally ------------------------------------------------------------------------------

def _counted(count: int, plural: str) -> str:
    if count != 1:
        return f"{count} {plural}"
    for suffix, tail in (("ies", "y"), ("ses", "s"), ("s", "")):
        if plural.endswith(suffix):
            return f"1 {plural[:-len(suffix)]}{tail}"
    return f"1 {plural}"


def elapsed(seconds: float) -> str:
    """`12.4s` / `2m05s`."""
    seconds = max(seconds, 0.0)
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}m{rest:02d}s"


@dataclass
class Tally:
    """What one turn did, counted from its finished calls (failed calls are not claimed)."""

    verbs: dict[str, dict[str, int]] = field(default_factory=dict)
    other: int = 0

    def record(self, name: str, failed: bool) -> None:
        if not name or failed or name.startswith("_"):
            return
        group = _TALLY.get(name)
        if group is None:
            self.other += 1
            return
        nouns = self.verbs.setdefault(group[0], {})
        nouns[group[1]] = nouns.get(group[1], 0) + 1

    def summary(self, seconds: float) -> str:
        """`12.4s · read 3 files · ran 1 command`, or '' for a quick turn that called nothing."""
        order = [v for v in _VERB_FIRST if v in self.verbs] + [v for v in self.verbs if v not in _VERB_FIRST]
        segments = [f"{verb} {', '.join(_counted(n, noun) for noun, n in self.verbs[verb].items() if n)}"
                    for verb in order]
        if self.other:
            segments.append(f"called {_counted(self.other, 'tools')}")
        if not segments and seconds < _MIN_TOOLLESS_SECONDS:
            return ""
        if len(segments) > _MAX_SEGMENTS:
            segments = [*segments[:_MAX_SEGMENTS], f"+{len(segments) - _MAX_SEGMENTS} more"]
        return " · ".join([elapsed(seconds), *segments])
