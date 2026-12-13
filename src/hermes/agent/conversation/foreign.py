"""Read Claude Code and Codex JSONL histories. Only plain conversation turns cross into Hermes."""

import hashlib
import json
import os
import stat
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from typing import BinaryIO, Literal

from hermes.core.json import JsonObject, NotJson, as_object, as_str, parse_object
from hermes.store.foreign import ForeignOrigin
from hermes.store.records import MessageRecord

type ForeignSource = Literal["claude", "codex"]
type Speaker = Literal["user", "assistant"]

LABELS: dict[ForeignSource, str] = {"claude": "Claude Code", "codex": "Codex CLI"}
MAX_LOG_BYTES = 32 * 1024 * 1024
MAX_SESSION_BYTES = 5 * 1024 * 1024
MAX_MESSAGES = 10_000
_CONTEXT_TAGS = frozenset({
    "user_instructions", "environment_context", "recommended_plugins", "skills_instructions",
    "permissions_instructions", "permissions-instructions", "turn_context", "command-name",
    "command-message", "local-command-stdout", "system-reminder",
})
_INVALID_TEXT = dict.fromkeys(range(0xD800, 0xE000), "\ufffd") | {0: "\ufffd"}


@dataclass(frozen=True, slots=True)
class ForeignTurn:
    role: Speaker
    content: str


@dataclass(frozen=True, slots=True)
class Conversation:
    origin: ForeignOrigin
    cwd: str | None
    title: str
    turns: tuple[ForeignTurn, ...]

    def directory(self) -> str | None:
        if self.cwd and Path(self.cwd).is_absolute() and Path(self.cwd).is_dir():
            return self.cwd
        return None

    def records(self) -> tuple[MessageRecord, ...]:
        """Preserve typed text even when it happens to look like a Hermes control message."""
        from hermes.agent.conversation import codec, wire
        from hermes.agent.conversation.parts import UserMessage

        # Main's portability limits apply to the normalized chat, independent of the log scan budget.
        if len(self.turns) > MAX_MESSAGES:
            raise ValueError("This conversation exceeds the 10,000 message import limit.")
        payload = [{"role": turn.role, "content": turn.content} for turn in self.turns]
        if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()) > MAX_SESSION_BYTES:
            raise ValueError("This conversation exceeds the 5 MB import limit.")
        now = time.time()
        records: list[MessageRecord] = []
        for turn in self.turns:
            if turn.role == "user":
                user = UserMessage.typed(turn.content)
                row = wire.stored(user)
                records.append(MessageRecord("user", row.content, now, api_content=row.api_content,
                                             display_metadata=codec.encode(user, row)))
            else:
                records.append(MessageRecord("assistant", turn.content, now))
        return tuple(records)


@dataclass(frozen=True, slots=True)
class Log:
    source: ForeignSource
    path: Path
    info: os.stat_result

    @property
    def handle(self) -> str:
        return hashlib.sha256(os.fsencode(f"{self.source}:{self.path}")).hexdigest()

    @property
    def position(self) -> tuple[int, str]:
        return self.info.st_mtime_ns, self.handle

    def read(self, *, limit: int | None = MAX_LOG_BYTES) -> Conversation:
        def regular(path: str | os.PathLike[str], flags: int) -> int:
            # If the file was replaced by a pipe, reach fstat without blocking on a writer.
            return os.open(path, flags | getattr(os, "O_NONBLOCK", 0))

        with open(self.path, "rb", opener=regular) as stream:
            actual = os.fstat(stream.fileno())
            if not stat.S_ISREG(actual.st_mode) or not os.path.samestat(self.info, actual):
                raise ValueError("Session changed. Refresh the list and try again.")
            if limit is not None and actual.st_size > limit:
                raise ValueError("This log exceeds the 32 MB preview and import limit")
            return _parse(self.source, self.path, _lines(stream, limit))


def discover(source: ForeignSource | None, environ: Mapping[str, str]) -> list[Log]:
    """Stat only. Both surfaces choose how many files to open, newest first."""
    files: dict[tuple[ForeignSource, Path], Log] = {}
    for tool in LABELS:
        if source and source != tool:
            continue
        if tool == "claude":
            var, folder, pattern = "CLAUDE_CONFIG_DIR", "projects", "*/*.jsonl"
        else:
            var, folder, pattern = "CODEX_HOME", "sessions", "**/rollout-*.jsonl"
        override = environ.get(var, "").strip()
        base = Path(override).expanduser() if override else Path.home() / f".{tool}"
        root = (base / folder).resolve()
        for path in root.glob(pattern):
            try:
                resolved = path.resolve(strict=True)
                if resolved.is_relative_to(root) and stat.S_ISREG((info := resolved.stat()).st_mode):
                    files[tool, resolved] = Log(tool, resolved, info)
            except OSError:
                continue  # A log may rotate or be inaccessible while its neighbour stays readable.
    return sorted(files.values(), key=lambda log: log.position, reverse=True)


def _lines(stream: BinaryIO, limit: int | None) -> Iterator[JsonObject]:
    size = 0
    while line := stream.readline(-1 if limit is None else limit - size + 1):
        size += len(line)
        if limit is not None and size > limit:
            raise ValueError("This log exceeds the 32 MB preview and import limit")
        try:
            yield parse_object(line.decode("utf-8-sig", errors="replace"))
        except NotJson:
            continue  # malformed records and the still-open last line of an active log


def _string(value: object) -> str | None:
    # SQLite content starting with NUL can carry a structured payload. Foreign logs are text only.
    return value.translate(_INVALID_TEXT) if isinstance(value, str) else None


def _context(text: str) -> bool:
    """Check the first opening tag, including tags with attributes."""
    if not text.startswith("<"):
        return False
    end = 1
    while end < len(text) and (text[end].isalnum() or text[end] in "_-"):
        end += 1
    return text[1:end].casefold() in _CONTEXT_TAGS


def _request_title(first: str) -> str:
    lines = iter(first.splitlines())
    for line in lines:
        label = line.lstrip("#")
        if 1 <= len(line) - len(label) <= 6 and label.strip().casefold() == "my request:":
            return next((text.strip() for text in lines if text.strip()), "")
    return ""


def _parse(source: ForeignSource, path: Path, records: Iterator[JsonObject]) -> Conversation:
    turns: list[ForeignTurn] = []
    cwd = ident = summary = None
    for entry in records:
        kind = entry.get("type")
        if source == "claude":
            if kind == "summary":
                summary = (_string(entry.get("summary")) or "").strip() or summary
            if kind not in ("user", "assistant") or entry.get("isSidechain") or entry.get("isMeta"):
                continue
            cwd = cwd or _string(entry.get("cwd"))
            ident = ident or _string(entry.get("sessionId"))
            message = as_object(entry.get("message"))
        else:
            payload = as_object(entry.get("payload"))
            if payload is None:
                continue
            if kind == "session_meta":
                cwd = _string(payload.get("cwd")) or cwd
                ident = _string(payload.get("session_id")) or _string(payload.get("id")) or ident
            if kind != "response_item":
                continue
            item = payload.get("type")
            if item in ("custom_tool_call", "function_call", "local_shell_call"):
                turns.append(ForeignTurn("assistant", _tool(payload)))
            message = payload if item == "message" else None
        if message and (turn := _turn(message)):
            turns.append(turn)
    if not turns:
        raise ValueError("This session has no readable conversation messages")
    first = next((turn.content for turn in turns if turn.role == "user"), "")
    heading = _request_title(first)
    title = (heading or summary or first or LABELS[source]).splitlines()[0].lstrip("# ")[:180]
    if turns[0].role == "assistant":
        turns.insert(0, ForeignTurn("user", "(imported conversation begins with an assistant reply)"))
    merged = tuple(ForeignTurn(role, "\n\n".join(turn.content for turn in group))
                   for role, group in groupby(turns, key=lambda turn: turn.role))
    tool = "claude-code" if source == "claude" else "codex-cli"
    return Conversation(ForeignOrigin(tool, str(path), ident), cwd, title or LABELS[source], merged)


def _turn(message: JsonObject) -> ForeignTurn | None:
    role = as_str(message.get("role"))
    if role not in ("user", "assistant"):
        return None
    content = message.get("content")
    blocks = content if isinstance(content, list) else [content]
    text = "\n\n".join(part for item in blocks if (part := _text(item).strip()))
    if not text or (role == "user" and _context(text)):
        return None
    return ForeignTurn(role, text)


def _tool(payload: JsonObject) -> str:
    name = _string(payload.get("name")) or _string(payload.get("tool")) or "tool"
    return f"[ran tool: {name}]"


def _text(item: object) -> str:
    if isinstance(item, str):
        return _string(item) or ""
    if block := as_object(item):
        match block.get("type"):
            case "text" | "input_text" | "output_text":
                return _string(block.get("text")) or ""
            case "tool_use":
                return _tool(block)
            case "image":
                return "[image]"
    return ""
