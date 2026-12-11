"""Old tool results made short: a one-line stub saying what the call did, and the exact original
saved under `$HERMES_HOME/cache/pruned/` with the stub naming the file, so `read_file` gets it back.

What is already short is a fact of the row (`Stub`, written here or read once from a stored row's text
by `conversation.legacy`), never found again in its text. Reading a tool's own output (its JSON's
`error`, `success`, `status`, `exit_code`, `total_count`) is reading the tool's words, not Hermes'.
"""

import hashlib
import json
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.agent.compaction.policy import texts
from hermes.agent.compaction.row_kinds import Entry, json_object, text_of
from hermes.agent.compaction.skills import marker
from hermes.agent.compaction.skills import rule as rule_text
from hermes.agent.conversation.parts import Output, Stub, StubKind
from hermes.core.ids import SessionId
from hermes.core.json import JsonObject

MIN_CHARS = 200                        # a result this short is never stubbed
_REFS = re.compile(r"cache/pruned/([A-Za-z0-9_.-]+)")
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
    payload = json_object(content)
    exit_code = payload.get("exit_code")
    code = str(exit_code) if isinstance(exit_code, int) and not isinstance(exit_code, bool) else "?"
    output = payload.get("output")
    lines = output.splitlines() if isinstance(output, str) else []
    count = len(lines) if isinstance(output, str) else (content.count("\n") + 1 if content.strip() else 0)
    stub = texts()["stubs"]["terminal"].format(cmd=command, code=code, count=count,
                                               lines="line" if count == 1 else "lines")
    last = next((line.strip() for line in reversed(lines) if line.strip()), "")
    room = min(120, MIN_CHARS - 1 - len(stub) - len(" | last: "))
    if code not in ("?", "0") and last and room >= 20:
        stub += f" | last: {last[:room]}"
    return stub


def summarize_result(name: str, arguments: str, body: Output | Stub) -> str:
    """One line for a tool result (*body*: as the tool returned it, or a stub of it being summarized
    again): the call, its target, how it ended, how much it returned."""
    content = body.content if isinstance(body.content, str) else ""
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
        total = json_object(content).get("total_count")
        count = str(total) if isinstance(total, int) and not isinstance(total, bool) else "?"
        return stubs["search_files"].format(target=args.get("target", "content"), pattern=args.get("pattern", "?"),
                                            path=args.get("path", "."), count=count)
    if name == "todo_list":
        return stubs["todo_list"]
    if name == "skill_view":
        return _skill_view(args, body)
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


def view_failed(body: Output | Stub) -> bool:
    """A `skill_view` that loaded nothing: its failure payload, or the stub of one."""
    if isinstance(body, Stub):
        return body.failed
    return isinstance(body.content, str) and bool(_failed(body.content))


def _skill_view(args: Mapping[str, Any], body: Output | Stub) -> str:
    """Any loaded body, however small, leaves the marker saying it is gone and how to reload it; a stub
    being summarized again keeps its own verdict."""
    skill = args.get("name", "?")
    content = body.content if isinstance(body.content, str) else ""
    failed = _failed(content) or (" FAILED" if view_failed(body) else "")
    keep = bool(body.skills) if isinstance(body, Stub) else not failed
    return f"[skill_view] name={skill}{failed} ({len(content):,} chars)" + (
        " " + marker(str(skill)) if skill != "?" and keep else "")


def view_stub(name: str, arguments: str, body: Output, *, unread: bool = False, excerpt: int = 0) -> Stub:
    """*body*'s stub (an unread one keeps its head and tail when that is shorter): the skills its
    marker names, and whether a `skill_view` had failed."""
    content = body.content if isinstance(body.content, str) else ""
    line = summarize_result(name, arguments, body)
    args = json_object(arguments)
    skill = args.get("name") if name == "skill_view" else None
    failed = name == "skill_view" and view_failed(body)
    skills = (str(skill),) if isinstance(skill, str) and skill and skill != "?" and not failed else ()
    if unread and excerpt and len(content) > excerpt * 2:
        long = (f"{line} — the full output was demoted unread; its first {excerpt:,} and last {excerpt:,} chars "
                "follow. Re-read the rest from the source (or page it with a narrower command) rather than "
                f"re-running this call.\n--- begin excerpt ---\n{content[:excerpt]}\n--- end of head / start of "
                f"tail ---\n{content[-excerpt:]}\n--- end excerpt ---")
        if len(long) < len(content):
            return Stub(StubKind.EXCERPT, long, None, skills, failed)
    return Stub(StubKind.STUB, line, None, skills, failed)


def pointer_text(ref: str, display: str) -> str:
    return texts()["stubs"]["pointer"] + display


def with_pointer(stub: Stub, ref: str, display: str) -> Stub:
    """*stub* naming its archived original (*ref*, shown to the model as *display*), the pointer ahead
    of a skill rule the stub carries."""
    pointer = pointer_text(ref, display)
    if not isinstance(stub.content, str):
        part: JsonObject = {"type": "text", "text": pointer.strip(" —")}
        return Stub(stub.kind, (*stub.content, part), ref, stub.skills, stub.failed, stub.ruled)
    head, sep, rule = stub.content.partition(f"\n\n{rule_text()}")
    return Stub(stub.kind, f"{head}{pointer}{sep}{rule}", ref, stub.skills, stub.failed, stub.ruled)


def has_pointer(entry: Entry) -> bool:
    return entry.stub is not None and entry.stub.archive is not None


def is_demoted(entry: Entry) -> bool:
    """A tail result already demoted at a compaction, or a stub naming its archived original."""
    stub = entry.stub
    return stub is not None and (stub.kind is StubKind.DEMOTED or stub.archive is not None)


def demotable(entry: Entry) -> bool:
    """A tool's own output long enough to stub (never one already shortened)."""
    return entry.role == "tool" and entry.stub is None and isinstance(entry.content, str) \
        and len(entry.content) > MIN_CHARS


def named_in(text: str) -> set[str]:
    """The `cache/pruned/<name>` archives *text* (a summary being written, a tool's output, a person's
    words) names."""
    return {f"cache/pruned/{name}" for name in _REFS.findall(text)}


def refs(rows: Iterable[Entry]) -> set[str]:
    """The `cache/pruned/<name>` archives the rows point at: a stub's or a summary's own, and any a
    tool's output or a person's words name."""
    found: set[str] = set()
    for entry in rows:
        if (stub := entry.stub) is not None:
            found.update((stub.archive,) if stub.archive else ())
            continue
        if (summary := entry.summary) is not None and summary.raw is None:
            found.update(summary.archives)
            continue
        content = entry.content
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, default=str)
        found.update(named_in(text))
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
        """Write *content* byte for byte, read it back; its ref (`cache/pruned/<name>`), or None on failure."""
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
        return f"cache/pruned/{name}"


def _filename(raw: str, ext: str) -> str:
    stem = _UNSAFE.sub("_", raw).strip("._-") or "tool_result"
    if stem != raw or len(stem) > _MAX_STEM:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
        stem = f"{stem[:_MAX_STEM].rstrip('._-') or 'tool_result'}_{digest}"
    return f"{stem}.{ext}"
