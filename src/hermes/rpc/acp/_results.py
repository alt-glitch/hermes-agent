"""The text a finished tool card shows: a reading of the tool's result, never its raw JSON.

Tools an editor sees most (file reads and edits, searches, commands, code, the web, todos,
memory, delegation, processes) have their own reading; any other JSON result is rendered as a
compact bullet list; plain text is shown as it is.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

type Json = Any
type Args = dict[str, Any]

EMPTY = (None, "", [], {})
_PRIORITY_KEYS = ("message", "status", "id", "task_id", "issue_id", "title", "name", "entity_id", "state", "service",
                  "url", "path", "file_path", "count", "total", "next_run")
_HEADLINE_KEYS = ("content", "message", "title", "name", "id")
_ITEM_KEYS = ("id", "status", "type", "scope", "quality_score", "score", "path", "url")


def text(name: str, result: str | None, data: Json, args: Args, *, polished: bool) -> str | None:
    """The card's text; None when the raw result is the best reading."""
    reader = _READERS.get(name)
    if reader is not None:
        return reader(name, result, data, args) if isinstance(data, dict) or name in _TEXT_TOO else None
    if not isinstance(data, (dict, list)):
        return result if polished and result and result.strip() else None
    return structured(name, data)


def web_extract_errors(data: Json) -> str | None:
    """`web_extract` reports failures only; a success is said by its title."""
    if not isinstance(data, dict):
        return None
    if data.get("success") is False and data.get("error"):
        return f"Web extract failed: {data.get('error')}"
    if not isinstance(results := data.get("results"), list):
        return None
    failures = []
    for item in results[:10]:
        error = str(item.get("error") or "").strip() if isinstance(item, dict) else ""
        if not error or error in ("None", "null"):
            continue
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or url or "Untitled").strip()
        failures.append(f"- {title}{f' — {url}' if url and url != title else ''}\n  Error: {truncate(error, 500)}")
    return "\n".join([f"Web extract failed for {_plural(len(failures), 'URL')}", *failures]) if failures else None


def failed(result: str | None, data: Json, name: str, *, polished: bool) -> bool:
    """A result that clearly failed. Plain text may mention "error" legitimately, so only a raised
    exception's marker and structured failures count."""
    if isinstance(result, str) and result.startswith("Error executing tool '"):
        return True
    if not isinstance(data, dict):
        return False
    code = data.get("exit_code", data.get("returncode"))
    if data.get("success") is False or data.get("ok") is False or (isinstance(code, int) and code != 0):
        return True
    return bool(polished and data.get("error") and not data.get("content"))


# Per-tool readings, each (name, result text, decoded result, arguments).


def _read_file(name: str, result: str | None, data: Args, args: Args) -> str | None:
    if data.get("error") and not data.get("content"):
        return f"Read failed: {data.get('error')}"
    if not isinstance(content := data.get("content"), str):
        return None
    bits = [f"{label} {args[key]}" for key, label in (("offset", "from line"), ("limit", "limit")) if args.get(key)]
    header = f"Read {str(args.get('path') or data.get('path') or 'file').strip()}"
    header += f" ({', '.join(bits)})" if bits else ""
    header += f" — {data.get('total_lines')} total lines" if data.get("total_lines") is not None else ""
    # Fenced so an editor does not read the `|` line numbers as a markdown table.
    longest = max((len(run) for run in content.split("`")[1::2]), default=0)
    fence = "`" * max(3, longest + 1)
    return truncate(f"{header}\n\n{fence}\n{content}\n{fence}")


def _edit(name: str, result: str | None, data: Json, args: Args) -> str:
    path = str(args.get("path") or "file").strip()
    done = f"✅ {name} completed for `{path}`"
    if not isinstance(data, dict):
        return truncate(result, 3000) if result and result.strip() else done
    if data.get("success") is False or data.get("error"):
        return f"{name} failed for {path}: {data.get('error', 'unknown error')}"
    lines = [done]
    if message := str(data.get("message") or "").strip():
        lines.append(message)
    if (replacements := data.get("replacements") or data.get("replacement_count")) is not None:
        lines.append(f"Replacements: {replacements}")
    if isinstance(files := data.get("files_modified"), list) and files:
        lines.append("Files: " + ", ".join(f"`{f}`" for f in files[:8]))
    return "\n".join(lines)


def _todo(name: str, result: str | None, data: Args, args: Args) -> str | None:
    if not isinstance(data.get("todos"), list):
        return None
    icon = {"completed": "✅", "in_progress": "🔄", "pending": "⏳", "cancelled": "✗"}
    todos = [t for t in data["todos"] if isinstance(t, dict)]
    by_id = {str(t.get("id") or ""): t for t in todos}

    def depth(item: Args) -> int:
        level, seen = 0, set()
        while (parent := str(item.get("parent") or "")) and parent in by_id and parent not in seen:
            seen.add(parent)
            level, item = level + 1, by_id[parent]
        return min(level, 4)

    lines = ["**Todo list**", ""]
    for item in todos:
        if content := str(item.get("content") or item.get("id") or "").strip():
            lines.append(f"{'  ' * depth(item)}- {icon.get(str(item.get('status') or 'pending'), '•')} {content}")
    if isinstance(summary := data.get("summary"), dict) and summary:
        cancelled = summary.get("cancelled", 0)
        progress = (f"{summary.get('completed', 0)} completed, {summary.get('in_progress', 0)} in progress, "
                    f"{summary.get('pending', 0)} pending" + (f", {cancelled} cancelled" if cancelled else ""))
        lines += ["", f"**Progress:** {progress}"]
    return "\n".join(lines)


def _search_files(name: str, result: str | None, data: Args, args: Args) -> str | None:
    files, matches = data.get("files"), data.get("matches")
    if isinstance(files, list):
        shown = min(len(files), 20)
        found = _plural(data.get("total_count", len(files)), "file")
        lines = ["File search results", f"Found {found}; showing {shown}.", "", *(f"- {p}" for p in files[:shown])]
        if data.get("truncated") or len(files) > shown:
            lines += ["", "Results truncated. Narrow the search, add path/file_glob, or use offset to page."]
        return truncate("\n".join(lines), 7000)
    if not isinstance(matches, list):
        return None
    shown = min(len(matches), 12)
    found = _plural(data.get("total_count", len(matches)), "match", "es")
    lines = ["Search results", f"Found {found}; showing {shown}.", ""]
    for match in matches[:shown]:
        if not isinstance(match, dict):
            lines.append(f"- {match}")
            continue
        path = str(_first(match, "path", "file", "filename") or "?")
        line = match.get("line") or match.get("line_number")
        lines.append(f"- {path}:{line}" if line else f"- {path}")
        if content := str(match.get("content") or match.get("text") or "").strip():
            lines.append(f"  {truncate(' '.join(content.split()), 300)}")
    if data.get("truncated") or len(matches) > shown:
        lines += ["", "Results truncated. Narrow the search, add file_glob, or use offset to page."]
    return truncate("\n".join(lines), 7000)


def _execute_code(name: str, result: str | None, data: Json, args: Args) -> str | None:
    if not isinstance(data, dict):
        return result if result and result.strip() else None
    code = data.get("exit_code")
    parts = [f"Exit code: {code}" if code is not None else "Execution complete"]
    if data.get("stdout_truncated"):
        total, kept, left = (data.get(k) for k in ("stdout_bytes_total", "stdout_bytes_captured",
                                                   "stdout_bytes_omitted"))
        parts += ["", f"Output truncated: captured {kept:,} of {total:,} bytes ({left:,} omitted)."
                  if all(isinstance(v, int) for v in (kept, total, left)) else "Output truncated."]
    for label, value in (("Warning:", str(data.get("warning") or "").strip()),
                         ("Output:", str(data.get("output") or "")), ("Error:", str(data.get("error") or ""))):
        if value:
            parts += ["", label, value]
    return truncate("\n".join(parts))


def _web_search(name: str, result: str | None, data: Args, args: Args) -> str | None:
    web = data["data"].get("web") if isinstance(data.get("data"), dict) else data.get("web")
    if not isinstance(web, list):
        return None
    lines = [f"Web results: {len(web)}"]
    for item in (i for i in web[:10] if isinstance(i, dict)):
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or item.get("url") or "result").strip()
        lines.append(f"• {title}" + (f" — {url}" if url else ""))
        if description := str(item.get("description") or "").strip():
            lines.append(f"  {description}")
    return truncate("\n".join(lines))


def _memory(name: str, result: str | None, data: Args, args: Args) -> str:
    action = str(args.get("action") or "").strip() or "memory"
    target = str(data.get("target") or args.get("target") or "memory")
    if data.get("success") is False:
        lines = [f"✗ Memory {action} failed ({target})", str(data.get("error") or "unknown error")]
        if isinstance(matches := data.get("matches"), list) and matches:
            lines += ["Matches:", *(f"- {truncate(str(m), 160)}" for m in matches[:5])]
        return "\n".join(lines)
    lines = [f"✅ Memory {action} saved ({target})"]
    lines += [str(data["message"])] if data.get("message") else []
    lines += [f"Entries: {data['entry_count']}"] if data.get("entry_count") is not None else []
    lines += [f"Usage: {data['usage']}"] if data.get("usage") else []
    # Never the whole memory: only the value this call wrote.
    if preview := str(args.get("content") or args.get("old_text") or "").strip():
        lines.append("Preview: " + truncate(preview, 300))
    return "\n".join(lines)


def _process(name: str, result: str | None, data: Json, args: Args) -> str | None:
    if not isinstance(data, dict):
        return result if result and result.strip() else None
    if data.get("success") is False and data.get("error"):
        return f"Process error: {data.get('error')}"
    action = str(args.get("action") or "").strip() or "process"
    if isinstance(processes := data.get("processes"), list):
        lines = [f"Processes: {len(processes)}"]
        for proc in processes[:20]:
            if not isinstance(proc, dict):
                lines.append(f"- {proc}")
                continue
            bits = [str(proc.get("status") or ("exited" if proc.get("exited") else "running"))]
            bits += [f"{label} {proc[key]}" for key, label in (("pid", "pid"), ("exit_code", "exit"))
                     if proc.get(key) is not None]
            command = str(proc.get("command") or "").strip()
            lines.append(f"- `{_first(proc, 'session_id', 'id') or '?'}` — {', '.join(bits)}"
                         + (f" — {command[:120]}" if command else ""))
        return "\n".join(lines + ([f"... {len(processes) - 20} more process(es)"] if len(processes) > 20 else []))
    status = str(data.get("status") or data.get("state") or action).strip()
    session = str(data.get("session_id") or args.get("session_id") or "").strip()
    lines = [f"Process {action}: {status}" + (f" (`{session}`)" if session else "")]
    for key, label in (("command", "Command"), ("pid", "PID"), ("exit_code", "Exit code"), ("returncode", "Exit code"),
                       ("lines", "Lines")):
        if data.get(key) is not None:
            lines.append(f"- **{label}:** {data.get(key)}")
    output, error = _first(data, "output", "new_output", "log", "stdout"), _first(data, "error", "stderr")
    for label, value, limit in (("Output:", output, 5000), ("Error:", error, 2000)):
        if value:
            lines += ["", label, truncate(str(value), limit)]
    if data.get("message") and not output and not error:
        lines.append(str(data.get("message")))
    return truncate("\n".join(lines), 7000)


def _delegate(name: str, result: str | None, data: Args, args: Args) -> str | None:
    if not isinstance(results := data.get("results"), list):
        return f"Delegation failed: {data.get('error')}" if data.get("error") else None
    total = data.get("total_duration_seconds")
    lines = [f"Delegation results: {_plural(len(results), 'task')}" + (f" in {total}s" if total is not None else "")]
    icon = {"completed": "✅", "failed": "✗", "error": "✗", "timeout": "⏱", "interrupted": "⚠"}
    for item in results:
        if not isinstance(item, dict):
            lines.append(f"- {item}")
            continue
        index, status = item.get("task_index"), str(item.get("status") or "unknown")
        bits = [str(item["model"])] if item.get("model") else []
        bits += [f"role={item['_child_role']}"] if item.get("_child_role") else []
        bits += [f"{item['duration_seconds']}s"] if item.get("duration_seconds") is not None else []
        lines += ["", f"{icon.get(status, '•')} Task {index + 1 if isinstance(index, int) else '?'}: {status}"
                  + (" (" + ", ".join(bits) + ")" if bits else "")]
        for key, prefix, limit in (("summary", "", 1200), ("error", "Error: ", 800)):
            if value := str(item.get(key) or "").strip():
                lines.append(prefix + truncate(value, limit))
        trace = item.get("tool_trace") if isinstance(item.get("tool_trace"), list) else []
        if names := [str(t.get("tool") or "?") for t in trace if isinstance(t, dict)]:
            lines.append("Tools: " + ", ".join(names[:12]) + (f" (+{len(names) - 12})" if len(names) > 12 else ""))
    return truncate("\n".join(lines), 8000)


_READERS: dict[str, Callable[[str, str | None, Any, Args], str | None]] = {
    "read_file": _read_file, "write_file": _edit, "patch": _edit, "todo": _todo, "search_files": _search_files,
    "execute_code": _execute_code, "web_search": _web_search, "memory": _memory, "process": _process,
    "delegate_task": _delegate,
}
# Readers that also take a result that is not a JSON object.
_TEXT_TOO = frozenset({"write_file", "patch", "execute_code", "process"})


# Any other JSON.


def structured(name: str, data: Json) -> str:
    if isinstance(data, list):
        lines = [f"{name}: {_plural(len(data), 'item')}"]
        for item in data[:12]:
            lines += bullets("", item, 0, 2) if isinstance(item, (dict, list)) else [f"- {truncate(str(item), 240)}"]
        return truncate("\n".join(lines + ([f"... {len(data) - 12} more items"] if len(data) > 12 else [])), 5000)
    if data.get("success") is False or data.get("error"):
        return f"{name} failed: {data.get('error', 'unknown error')}"
    lines = [f"✅ {name} completed" if data.get("success") is True else f"{name} result"]
    shown = [key for key in _PRIORITY_KEYS if data.get(key) not in EMPTY]
    lines += [f"- **{key}:** {truncate(str(data[key]), 500)}" for key in shown]
    for key, value in data.items():
        if key in shown or key in ("success", "raw", "content", "entries") or value in EMPTY:
            continue
        lines += bullets(str(key), value, 0, 3)
        if len(lines) >= 40:
            lines.append("- ... more fields truncated")
            break
    if isinstance(content := data.get("content"), str) and content.strip():
        lines += ["", truncate(content.strip(), 1500)]
    return truncate("\n".join(lines), 7000)


def bullets(key: str, value: Json, indent: int, depth: int) -> list[str]:
    """A nested JSON value as compact markdown bullets: at most *depth* levels, 8 entries each."""
    pad = "  " * indent

    def line(body: str) -> str:
        return f"{pad}- **{key}:** {body}" if key else f"{pad}- {body}"

    if value in EMPTY:
        return []
    if depth <= 0:
        return [line(truncate(json.dumps(value, ensure_ascii=False, default=str)
                              if isinstance(value, (dict, list)) else str(value), 240))]
    if isinstance(value, dict):
        lines = [f"{pad}- **{key}:**" if key else f"{pad}- {len(value)} fields"]
        shown = 0
        for child_key, child in value.items():
            if child in EMPTY:
                continue
            lines += bullets(str(child_key), child, indent + 1, depth - 1)
            shown += 1
            if shown >= 8:
                lines += [f"{pad}  - ... {len(value) - shown} more fields"] if len(value) > shown else []
                break
        return lines
    if isinstance(value, list):
        return [line(_plural(len(value), "item")), *_items(value, pad, indent, depth)]
    return [line(truncate(str(value), 500))]


def _items(items: list[Json], pad: str, indent: int, depth: int) -> list[str]:
    lines: list[str] = []
    for number, item in enumerate(items[:8], 1):
        if isinstance(item, dict) and (headline := str(_first(item, *_HEADLINE_KEYS) or "").strip()):
            lines.append(f"{pad}  {number}. {truncate(headline, 220)}")
            lines += [f"{pad}    - **{k}:** {truncate(str(item[k]), 180)}" for k in _ITEM_KEYS
                      if item.get(k) not in EMPTY]
        elif isinstance(item, dict):
            lines.append(f"{pad}  {number}.")
            for child_key, child in list(item.items())[:8]:
                lines += bullets(str(child_key), child, indent + 2, depth - 1)
        elif isinstance(item, list):
            lines.append(f"{pad}  {number}. {len(item)} items")
            for nested in item[:8]:
                lines += bullets("", nested, indent + 2, depth - 1)
        else:
            lines.append(f"{pad}  {number}. {truncate(str(item), 240)}")
    return lines + ([f"{pad}  ... {len(items) - 8} more items"] if len(items) > 8 else [])


# Text helpers.


def _first(data: Args, *keys: str) -> Json:
    return next((data[k] for k in keys if data.get(k)), None)


def _plural(count: int, word: str, suffix: str = "s") -> str:
    return f"{count} {word}{suffix if count != 1 else ''}"


def truncate(text: str, limit: int = 5000) -> str:
    return text if len(text) <= limit else text[:max(0, limit - 100)] + f"\n... ({len(text)} chars total, truncated)"
