"""Old tool results made short: a one-line stub saying what the call did, and the exact original
saved under `$HERMES_HOME/cache/pruned/` with the stub naming the file, so `read_file` gets it back."""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.agent.compaction._policy import texts
from hermes.agent.compaction._rows import json_object
from hermes.agent.compaction._skills import MARKER_PREFIX, marker, without_rule
from hermes.agent.compaction._skills import rule as rule_text
from hermes.core.ids import SessionId

MIN_CHARS = 200                        # a result this short is never stubbed
_POINTER = re.compile(r" — full result: \S*cache/pruned/[A-Za-z0-9_.-]+")
_REFS = re.compile(r"cache/pruned/([A-Za-z0-9_.-]+)")
_DEMOTED = re.compile(r"\[[^\s\]]* output demoted at compaction — [\d,]+ chars preserved in session history\.")
_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]+")
_MAX_STEM = 120


def _arg(args: Mapping[str, Any], key: str) -> str:
    value = args.get(key, "")
    return value if isinstance(value, str) else "" if value is None else str(value)


def _failed(content: str) -> str:
    """` FAILED: <error>` for a payload with an `error` or `success: false`, so a failure never
    compresses into the line a success would."""
    payload = json_object(content)
    error = payload.get("error")
    if not error and payload.get("success") is not False:
        return ""
    preview = " ".join(str(error).split())[:80] if error else ""
    return f" FAILED: {preview}" if preview else " FAILED"


def _refused(name: str, args: Mapping[str, Any], content: str) -> str | None:
    """A call an approval refused is never described as done, and keeps its "do not retry"."""
    stubs, payload = texts()["stubs"], json_object(content)
    status = payload.get("status")
    error = payload.get("error") if isinstance(payload.get("error"), str) else ""
    if not error and content.lstrip().startswith("BLOCKED"):
        error = content.strip()
    if status == "pending_approval":
        outcome = stubs["pending"]
    elif error and (status == "blocked" or error.lstrip().startswith("BLOCKED")):
        outcome = stubs["blocked"] + (stubs["not_consented"] if "NOT consented" in error else "")
    else:
        return None
    target = _arg(args, "command") or _arg(args, "path")
    target = f" `{target if len(target) <= 60 else target[:57] + '...'}`" if target else ""
    return f"[{name}]{target} {outcome}"[:MIN_CHARS - 1]


def _terminal(args: Mapping[str, Any], content: str) -> str:
    command = " ".join(_arg(args, "command").splitlines())
    command = command if len(command) <= 80 else command[:77] + "..."
    code = m.group(1) if (m := re.search(r'"exit_code"\s*:\s*(-?\d+)', content)) else "?"
    output = json_object(content).get("output")
    lines = output.splitlines() if isinstance(output, str) else []
    count = len(lines) if isinstance(output, str) else (content.count("\n") + 1 if content.strip() else 0)
    stub = texts()["stubs"]["terminal"].format(cmd=command, code=code, count=count,
                                               lines="line" if count == 1 else "lines")
    last = next((line.strip() for line in reversed(lines) if line.strip()), "")
    room = min(120, MIN_CHARS - 1 - len(stub) - len(" | last: "))
    if code not in ("?", "0") and last and room >= 20:
        stub += f" | last: {last[:room]}"
    return stub


def summarize_result(name: str, arguments: str, content: str) -> str:
    """One line for a tool result: the call, its target, how it ended, how much it returned."""
    stubs, args = texts()["stubs"], json_object(arguments)
    if (refused := _refused(name, args, content)) is not None:
        return refused
    size = len(content)
    if name == "terminal":
        return _terminal(args, content)
    if name == "write_file":
        if failed := _failed(content):
            return stubs["write_failed"].format(path=args.get("path", "?"), failed=failed)
        lines = _arg(args, "content").count("\n") + 1 if args.get("content") else "?"
        return stubs["write_ok"].format(path=args.get("path", "?"), lines=lines)
    if name == "search_files":
        count = m.group(1) if (m := re.search(r'"total_count"\s*:\s*(\d+)', content)) else "?"
        return stubs["search_files"].format(target=args.get("target", "content"), pattern=args.get("pattern", "?"),
                                            path=args.get("path", "."), count=count)
    if name == "todo_list":
        return stubs["todo_list"]
    if name == "skill_view":
        return _skill_view(args, content)
    if name in stubs["templates"]:
        template, defaults = stubs["templates"][name]
        return template.format_map({**defaults, **args, "content_len": size}) + _failed(content)
    preview = ""
    for key, value in args.items():
        preview += f" {key}={' '.join(str(value).splitlines())[:40]}"
        if len(preview) >= 120:
            preview = preview[:120]
            break
    return stubs["other"].format(name=name, args=preview, content_len=size) + _failed(content)


def view_failed(content: object) -> bool:
    """A `skill_view` that loaded nothing: its failure payload, or the stub of one."""
    if not isinstance(content, str):
        return False
    return bool(_failed(content)) or (content.startswith("[skill_view] ") and " FAILED" in content.split(" (", 1)[0])


def _skill_view(args: Mapping[str, Any], content: str) -> str:
    """Any loaded body, however small, leaves the marker saying it is gone and how to reload it; a stub
    being summarized again keeps its own verdict."""
    skill = args.get("name", "?")
    failed = _failed(content) or (" FAILED" if view_failed(content) else "")
    keep = MARKER_PREFIX in content if is_stub(content) else not failed
    return f"[skill_view] name={skill}{failed} ({len(content):,} chars)" + (
        " " + marker(str(skill)) if skill != "?" and keep else "")


def with_pointer(content: object, pointer: str) -> Any:
    """A stub naming its archived original, the pointer ahead of a skill rule the stub carries."""
    if isinstance(content, list):
        return [*content, {"type": "text", "text": pointer.strip(" —")}]
    head, sep, rule = str(content).partition(f"\n\n{rule_text()}")
    return f"{head}{pointer}{sep}{rule}"


def has_pointer(content: str) -> bool:
    return len(content) < 2_000 and texts()["stubs"]["pointer"] in content and _POINTER.search(content) is not None


def is_demoted(content: str) -> bool:
    """A tail result already demoted at a compaction, or a stub naming its archived original."""
    return (len(content) < 1_000 and _DEMOTED.match(content) is not None) or has_pointer(content)


def is_stub(content: str) -> bool:
    """Already short: a one-line stub (the skill rule a stub may carry aside), a demoted row, or a
    pointer to its archived original."""
    content = without_rule(content)
    one_line = content.startswith("[") and (" chars)" in content or " chars result)" in content) and len(content) < 400
    return one_line or is_demoted(content)


def demotable(content: object) -> bool:
    stubs = texts()["stubs"]
    return (isinstance(content, str) and len(content) > MIN_CHARS and content != stubs["placeholder"]
            and not content.startswith(("[Duplicate tool output", "[screenshot removed")) and not is_stub(content))


def refs(rows: Iterable[Mapping[str, Any]]) -> set[str]:
    """The `cache/pruned/<name>` archives the rows' text points at."""
    found: set[str] = set()
    for row in rows:
        content = row.get("content")
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
        found.update(f"cache/pruned/{name}" for name in _REFS.findall(text))
    return found


@dataclass(slots=True)
class Archive:
    """Writes originals for one compaction (one session id, one timestamp)."""

    home: Path
    display_home: str                  # how the model's `read_file` names the home: `~/...` or absolute
    session_id: SessionId
    stamp: str = field(default_factory=lambda: time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))

    def display(self, ref: str) -> str:
        return f"{self.display_home}/{ref}"

    def save(self, content: str, tool: str, call_id: str) -> str | None:
        """Write *content* byte for byte, read it back; the pointer to append, or None on failure."""
        try:
            json.loads(content)
            ext = "json"
        except ValueError:
            ext = "txt"
        short = hashlib.sha256(call_id.encode("utf-8")).hexdigest()[:8]
        folder = self.home / "cache" / "pruned"
        data = content.encode("utf-8", errors="replace")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            name = next(n for k in range(1_000) if not (folder / (n := _filename(
                f"{self.session_id or 'session'}_{self.stamp}_{tool}_{short}" + (f"_{k}" if k else ""), ext))).exists())
            path = folder / name
            with path.open("xb") as handle:
                handle.write(data)
            if path.read_bytes() != data:
                path.unlink()
                return None
        except (OSError, StopIteration):
            return None
        return texts()["stubs"]["pointer"] + self.display(f"cache/pruned/{name}")


def _filename(raw: str, ext: str) -> str:
    stem = _UNSAFE.sub("_", raw).strip("._-") or "tool_result"
    if stem != raw or len(stem) > _MAX_STEM:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
        stem = f"{stem[:_MAX_STEM].rstrip('._-') or 'tool_result'}_{digest}"
    return f"{stem}.{ext}"
