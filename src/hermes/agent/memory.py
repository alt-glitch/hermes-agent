"""External memory providers: what a provider plugs into and what the conversation does with it, as
`main` does (`agent/memory_provider.py`, `agent/memory_manager.py`, `agent/memory_context.py`).

A provider adds to the built-in memory files, never replaces them:
- its `system_prompt_block()` joins the prompt after the memory blocks, and its tools join tools[]
  after the built-in ones, both only where the `memory` toolset is on;
- before each turn it hears `on_turn_start`, and unless the message is trivial its `prefetch` is
  fenced as recalled context onto what the model is sent for that message (the stored message stays
  the user's words; later requests replay the same bytes);
- after a turn that answered, `sync_turn` and `queue_prefetch` run in the background, so a slow
  provider never holds up the next turn;
- a committed write of the built-in `memory` tool is mirrored to it (`on_memory_write`, a patch as
  the replace it amounts to), never a refused or staged one;
- before a compaction its `on_pre_compress` text goes to the summarizer, and after one it hears the
  rows that left (`on_session_end`); a delegated child's result reaches it (`on_delegation`);
- on close it hears the conversation (`on_session_end`), then `shutdown`, once the background
  work is done (bounded).
Everything a provider is handed has its secrets masked first (providers archive what they get). A
provider that raises is logged and skipped: memory is never worth failing a turn over. A provider
that reports itself unavailable is left out, and the user is told once per home and process.

Whatever the provider, a reply that echoes a recalled-context block has it dropped from what the
user is shown (`fence_reply`, `shown` for the stream); the stored reply keeps the model's text.

The public contract lives in `hermes_plugin.memory`. A session may also inject a provider directly.
"""

import inspect
import json
import logging
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from hermes_plugin.memory import MemoryProvider as MemoryProvider
from hermes_plugin.memory import MemorySessionId

from hermes.agent.failures import only_explainer
from hermes.agent.notices import Kind, Notice, render
from hermes.core import fs
from hermes.core.home import Home
from hermes.core.ids import SessionId
from hermes.core.json import JsonMapping, JsonObject, as_object
from hermes.core.proc import ProcessId
from hermes.core.redact import Mode, Redactor, is_secret_field_name
from hermes.model import ReasoningDelta, TextDelta
from hermes.tools import ToolContext, ToolSpec, ToolSurface
from hermes.tools.scheduling.replies import NO_RESPONSE, silent

if TYPE_CHECKING:
    from pathlib import Path

    from hermes_plugin.hooks import ToolStart

    from hermes.agent.events import Event, EventSink
    from hermes.plugins import MemoryBinding
    from hermes.tools.registry.types import ToolHooks

logger = logging.getLogger(__name__)

TRIVIAL = re.compile(
    r'^(yes|no|ok|okay|sure|thanks|thank you|y|n|yep|nope|yeah|nah|'
    r'hi|hey|hello|yo|sup|'
    r'continue|go ahead|do it|proceed|got it|cool|nice|great|done|next|lgtm|k)'
    r'[\s!?.:;,"' + "'" + r'~\u2018\u2019\u201c\u201d\u2014\u2013\u2026()\[\]{}<>*&^%$#@!+=`\u00a0]*$',
    re.IGNORECASE)
_FENCE_TAG = re.compile(r"</?\s*memory-context\s*>", re.IGNORECASE)
_FENCED = re.compile(r"<\s*memory-context\s*>[\s\S]*?</\s*memory-context\s*>", re.IGNORECASE)
_NOTE = re.compile(
    r"\[System note:\s*The following is recalled memory context,\s*NOT new user input\.\s*Treat as "
    r"(?:informational background data|authoritative reference data[^\]]*)\.\]\s*", re.IGNORECASE)
_BULLET = re.compile(r"[-*+]\s+\S")
RECALL_NOTE = ("The following is recalled memory context, NOT new user input. Treat as authoritative reference "
               "data — this is the agent's persistent memory and should inform all responses.")
# The recall as a notice (`main` fenced it in `<memory-context>` with a bracket note: still stripped below).
_RECALLED = re.compile(r'<hermes-notice kind="memory-recall"[^>\n]*>\n[\s\S]*?\n</hermes-notice>')
_CORE_TOOLS_GUARD = frozenset({"memory"})
# A secret masked anywhere in one hand-off is masked everywhere in it: a key found in a tool result
# is also caught where the model repeated it bare.
_TOKEN = re.compile(r"[A-Za-z0-9_\-./+]{16,}")
_MIRRORED = frozenset({"add", "replace", "patch", "remove"})
_BEFORE = {"replace": "replaced", "patch": "patched", "remove": "removed"}
_NOTICES = "memory_notices.json"     # under `<home>/state/`: provider -> the process that told the user
UNAVAILABLE = ("⚠ Memory provider {name!r} is selected but reports unavailable — external memory is disabled for "
               "this session (built-in memory still works). Check the provider's credentials/config with 'hermes "
               "memory status'. Note: systemd/gateway services do not inherit ~/.hermes/.env automatically; set any "
               "required variables in the service environment.{reason}")


class Inactive(MemoryProvider):
    """Represent a configured plugin that failed to load without retaining or exposing its exception.
    *notice*, when given, is the whole message the user sees instead of the generic one (a provider this
    version leaves out says so)."""

    def __init__(self, name: str, notice: str = "") -> None:
        self.name = name
        self.notice = notice

    def is_available(self) -> bool:
        return False

    def unavailable_reason(self) -> str:
        return "Check the selected plugin with hermes memory status."


class CheckpointUnavailable(RuntimeError):
    """The transcript must be kept because its required checkpoint did not complete."""


def _evidence(rows: Sequence[JsonMapping], summaries: set[int] | frozenset[int]) -> list[JsonObject]:
    """Only direct evidence for v2. Never teach an old summary or tool output back to the provider."""
    evidence: list[JsonObject] = []
    for index, row in enumerate(rows):
        if index in summaries or row.get("_compressed_summary") or row.get("role") not in ("user", "assistant"):
            continue
        item = dict(row)
        if row.get("role") == "assistant" and item.pop("tool_calls", None):
            text = row.get("content")
            if not (text.strip() if isinstance(text, str) else text):
                continue
        evidence.append(item)
    return evidence


def trivial(text: str) -> bool:
    """Empty input, a slash command or a bare greeting: nothing worth recalling for."""
    stripped = text.strip()
    return not stripped or stripped.startswith("/") or bool(TRIVIAL.match(stripped))


def fenced(recalled: str) -> str:
    """Recalled context as the model is sent it: a provider's own fences stripped, a bullet a section
    already stated dropped, then the `memory-recall` notice with `main`'s note."""
    if not recalled.strip():
        return ""
    clean = recalled
    for pattern in (_FENCED, _NOTE, _FENCE_TAG):
        clean = pattern.sub("", clean)
    return render(Notice(Kind.MEMORY, f"{RECALL_NOTE}\n\n{_deduplicated(clean)}"))


def without_recall(text: str) -> str:
    """*text* (a side model's answer) without any recalled memory it echoed, in any form a recall was
    ever fenced in (the notice, `main`'s `<memory-context>` and its note, a stray tag)."""
    for pattern in (_RECALLED, _FENCED, _NOTE, _FENCE_TAG):
        text = pattern.sub("", text)
    return text


def unfenced(text: str) -> str:
    """*text* without the recalled context fenced onto it: the words the user typed."""
    return _RECALLED.sub("", _FENCED.sub("", text)).rstrip()


def _deduplicated(text: str) -> str:
    lines, seen, kept = text.split("\n"), set[str](), list[str]()
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped and line[0].isspace():
            kept.append(line)
            continue
        bullet = bool(_BULLET.match(stripped))
        if stripped and not bullet:
            seen.clear()
        if bullet:
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if not (following.strip() and following[0].isspace()):
                if stripped in seen:
                    continue
                seen.add(stripped)
        kept.append(line)
    return "\n".join(kept)


def exposed(surface: ToolSurface, enabled: Sequence[str] | None, disabled: Sequence[str]) -> bool:
    """`main`'s gate: the provider's block and tools only where the `memory` toolset is on."""
    if {"memory", "all", "*"}.intersection(disabled):
        return False
    return "memory" in surface.names or enabled is None or "memory" in enabled


def joining(provider: MemoryProvider | None, home: Home) -> tuple[MemoryProvider | None, str]:
    """The provider if it may join, and the notice for a user whose provider reports itself
    unavailable: once per home and process (a gateway opens a conversation per chat; it is news
    once), "" otherwise."""
    if provider is None or _ask(provider, "is_available", provider.is_available, True):
        return provider, ""
    me, told, path = ProcessId.current(), [False], home.path / "state" / _NOTICES

    def mark(notices: JsonObject) -> None:
        try:
            told[0] = ProcessId.parse(notices.get(provider.name)) == me
        except (TypeError, ValueError, KeyError):
            told[0] = False
        notices[provider.name] = me.to_json()

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fs.update_json(path, mark, default=dict)
    except (OSError, fs.CorruptFile):
        logger.warning("memory provider %r: could not record its notice in %s", provider.name, path)
    if told[0]:
        return None, ""
    reason = str(_ask(provider, "unavailable_reason", provider.unavailable_reason, "") or "").strip()
    notice = (provider.notice if isinstance(provider, Inactive) and provider.notice else
              UNAVAILABLE.format(name=provider.name, reason=f" {reason}" if reason else ""))
    logger.warning("%s", notice)
    return None, notice


def _ask[T](provider: MemoryProvider, hook: str, call: Callable[[], T], default: T) -> T:
    try:
        return call()
    except Exception:
        logger.warning("memory provider %r: %s failed", provider.name, hook, exc_info=True)
        return default


def _delivered(reply: object) -> bool:
    if isinstance(reply, list):
        reply = "\n".join(str(part.get("text") or "") for part in reply if isinstance(part, dict))
    text = reply.strip() if isinstance(reply, str) else ""
    return bool(text) and text != NO_RESPONSE and not silent(text) and not only_explainer(text)


class Memory:
    """One conversation's provider: every call guarded and its arguments scrubbed, the after-turn
    work on one background thread."""

    def __init__(self, provider: MemoryProvider, session_id: str, platform: str = "cli", *,
                 binding: MemoryBinding | None = None, fork_of: str | None = None) -> None:
        self._binding = binding
        self._fork_of = fork_of
        self._checkpoint_ready = fork_of is None
        self._cron_delivered: bool | None = None
        self.provider, self.session_id, self.platform = provider, MemorySessionId(session_id), platform
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="memory-sync")
        self._pending: list[Future[None]] = []
        self._lock = threading.Lock()
        self._redactor = Redactor()
        self._closed = False

    def initialize(self, session_id: SessionId, *, cwd: Path, model: str) -> None:
        self.session_id = MemorySessionId(session_id)

        def start() -> bool:
            scope = {"agent_context": "subagent"} if self._fork_of is not None else {}
            if self._fork_of:
                scope["parent_session_id"] = self._fork_of
            self.provider.initialize(self.session_id, platform=self.platform, cwd=str(cwd), model=model, **scope)
            return True

        self._checkpoint_ready = self._guarded("initialize", start, False)

    def _guarded[T](self, hook: str, call: Callable[[], T], default: T) -> T:
        # A checkpoint-required child cannot recall, mirror, or archive its work
        # as ordinary user turns. Enforce this even when a plugin ignores scope.
        if self._fork_of is not None and hook not in ("initialize", "on_pre_compress", "shutdown"):
            return default
        if self._binding is not None:
            return self._binding.invoke(hook, call, default)
        return _ask(self.provider, hook, call, default)

    def _scrubbed(self, values: Sequence[object], urls: bool) -> list[object]:
        """Copies of *values* with every secret masked (inline `data:` media passes). *urls*: also
        credentials in URLs (off for a tool argument the provider may fetch)."""
        mode, learned = Mode(force=True, egress=True, urls=urls), set[str]()

        def scrub(text: str) -> str:
            out = str(self._redactor.redact(text, mode))
            if out != text:
                learned.update(set(_TOKEN.findall(text)) - set(_TOKEN.findall(out)))
            return out

        out = [_walk(value, scrub) for value in values]
        if learned:
            pattern = re.compile("|".join(map(re.escape, sorted(learned, key=len, reverse=True))))
            out = [_walk(value, lambda t: pattern.sub("[redacted]", t)) for value in out]
        return out

    def scrubbed_texts(self, *texts: str) -> tuple[str, ...]:
        return tuple(str(text) for text in self._scrubbed(texts, True))

    def scrubbed_object(self, value: JsonMapping, *, urls: bool = True) -> JsonObject:
        return as_object(self._scrubbed([dict(value)], urls)[0]) or {}

    def scrubbed_rows(self, rows: Sequence[JsonMapping]) -> list[JsonObject]:
        return [as_object(row) or {} for row in self._scrubbed(conversation(rows), True)]  # rows as written

    def with_tools(self, surface: ToolSurface) -> ToolSurface:
        """*surface* with the provider's tools after its own (a name already there is skipped)."""
        tools, specs = list(surface.tools), dict(surface.specs)
        for raw in self._guarded("tool_schemas", lambda: tuple(self.provider.tool_schemas()), ()):
            named = _schema(raw)
            if named is None or named[0] in surface.names or named[0] in _CORE_TOOLS_GUARD or named[0] in specs:
                continue
            name, schema = named
            tools.append({"type": "function", "function": schema})
            specs[name] = ToolSpec(name, "memory", schema, handler=self._handler(name))
        return replace(surface, tools=tuple(tools), specs=MappingProxyType(specs))

    def _handler(self, name: str) -> Callable[[dict[str, Any], ToolContext], str]:
        def handle(args: dict[str, Any], _ctx: ToolContext) -> str:
            clean = self.scrubbed_object(args, urls=False)
            if self._binding is None:
                return self.provider.handle_tool_call(name, clean)
            return self._binding.invoke("handle_tool_call", lambda: self.provider.handle_tool_call(name, clean),
                                        '{"error":"The memory provider could not run this tool."}')
        return handle

    def block(self) -> str:
        return self._guarded("system_prompt_block", lambda: self.provider.system_prompt_block(), "") or ""

    def turn_started(self, turn: int, query: str, *, model: str, previous: str) -> str:
        """The fenced recall for this turn's message ("" when nothing was recalled)."""
        message, previous = self.scrubbed_texts(query, previous)
        self._guarded("on_turn_start", lambda: self.provider.on_turn_start(
            turn, message, model=model, previous_message=previous), None)
        if trivial(query):
            return ""
        return fenced(self._guarded("prefetch", lambda: self.provider.prefetch(message, session_id=self.session_id),
                                    "") or "")

    def turn_answered(self, user: str, assistant: str) -> None:
        """In the background: the turn to the provider, then the next prefetch keyed on it."""
        if self._fork_of is not None:
            return
        if self.platform == "cron":
            self._cron_delivered = _delivered(assistant)
            if not self._cron_delivered:
                return
        if not (user.strip() and assistant.strip()):
            return
        user, assistant = self.scrubbed_texts(user, assistant)

        def sync() -> None:
            self._guarded("sync_turn", lambda: self.provider.sync_turn(user, assistant, session_id=self.session_id),
                          None)
            if not trivial(user):
                self._guarded("queue_prefetch",
                              lambda: self.provider.queue_prefetch(user, session_id=self.session_id), None)

        with self._lock:
            self._pending = [f for f in self._pending if not f.done()]
            self._pending.append(self._pool.submit(sync))

    def watching(self, ctx: ToolContext) -> ToolContext:
        """*ctx* whose committed `memory` tool writes are mirrored to the provider."""
        return replace(ctx, hooks=_Mirror(self, ctx.hooks))

    def mirror(self, result: str, args: JsonMapping, call_id: str) -> None:
        """`on_memory_write` for each change a built-in `memory` call committed (*result* is its JSON)."""
        try:
            outcome = json.loads(result)
        except ValueError:
            return
        if not (isinstance(outcome, dict) and outcome.get("success") is True and outcome.get("staged") is not True):
            return
        target, operations = str(args.get("target") or "memory"), args.get("operations")
        batch = isinstance(operations, list) and bool(operations)
        for n, op in enumerate(operations if batch else [args], 1):
            action = str(op.get("action") or "") if isinstance(op, Mapping) else ""
            if action not in _MIRRORED:
                continue
            assert isinstance(op, Mapping)
            metadata = self._provenance(call_id)
            if old := op.get("old_text"):
                metadata["old_text"] = str(old)
            if previous := _entry(outcome, _BEFORE.get(action), n if batch else None):
                metadata["previous_content"] = previous
            content = str(op.get("content") or op.get("new_text") or "")
            if action == "patch":  # to a provider a patch rewrote the whole entry: the replace it amounts to
                action, content = "replace", _entry(outcome, "patched", n if batch else None, after=True)
            clean_content, clean_metadata = self._scrubbed([content, dict(metadata)], True)  # one pass: a secret
            content, metadata = str(clean_content), as_object(clean_metadata) or {}  # found in one is masked in both
            self._guarded("on_memory_write", lambda a=action, c=content, m=metadata: self.provider.on_memory_write(
                a, target, c, m), None)

    def _provenance(self, call_id: str) -> JsonObject:
        fields = {"write_origin": "assistant_tool", "execution_context": "foreground", "session_id": self.session_id,
                  "platform": self.platform, "tool_name": "memory", "task_id": self.session_id,
                  "tool_call_id": call_id}
        return {key: value for key, value in fields.items() if value}

    def pre_compress(self, rows: Sequence[JsonMapping], *, require_checkpoint: bool = False,
                     summaries: set[int] | frozenset[int] = frozenset()) -> str:
        """A v2 callback saves direct evidence. Its return text is optional even on success."""
        if require_checkpoint and not self._checkpoint_ready:
            raise CheckpointUnavailable("Memory checkpoint initialization failed. The transcript was kept.")

        def checkpoint() -> str:
            try:
                v2 = int(self.provider.pre_compress_checkpoint_api_version) >= 2
            except (AttributeError, TypeError, ValueError, OverflowError):
                v2 = False
            if require_checkpoint and (not v2 or type(self.provider).on_pre_compress is MemoryProvider.on_pre_compress):
                raise CheckpointUnavailable("The provider does not support memory checkpoint API v2.")
            given = self.scrubbed_rows(_evidence(rows, summaries) if v2 else rows)
            hook = self.provider.on_pre_compress
            options = {}
            if v2:
                # Inspect before calling. Retrying a TypeError could repeat a durable write.
                try:
                    inspect.signature(hook).bind(given, require_checkpoint=require_checkpoint)
                except (TypeError, ValueError):
                    pass
                else:
                    options["require_checkpoint"] = require_checkpoint
            text = hook(given, **options)
            return text if isinstance(text, str) and text.strip() else ""

        result = self._guarded("on_pre_compress", checkpoint, None)
        if result is None and require_checkpoint:
            raise CheckpointUnavailable("Memory checkpoint API v2 did not complete. The transcript was kept.")
        return result or ""

    def delegated(self, task: str, result: str, child_session_id: SessionId | None) -> None:
        task, result = self.scrubbed_texts(task, result)
        self._guarded("on_delegation", lambda: self.provider.on_delegation(
            task, result, child_session_id=MemorySessionId(child_session_id) if child_session_id else ""), None)

    def ended(self, rows: Sequence[JsonMapping]) -> None:
        """`on_session_end` with *rows* (the conversation's, or those a compaction took away)."""
        if self.platform == "cron":
            if self._cron_delivered is False:
                return
            if self._cron_delivered is None:
                last = next((row for row in reversed(rows) if row.get("role") == "assistant"), None)
                if last and not last.get("tool_calls") and not _delivered(last.get("content")):
                    return
        given = self.scrubbed_rows(rows)
        self._guarded("on_session_end", lambda: self.provider.on_session_end(given), None)

    def _shutdown(self) -> None:
        if self._binding is not None:
            self._binding.close()
        else:
            self._guarded("shutdown", lambda: self.provider.shutdown(), None)

    def discard(self) -> None:
        """An open failed. Release the provider without archiving a conversation."""
        if not self._closed:
            self._closed = True
            self._pool.shutdown(wait=False)
            self._shutdown()

    def close(self, rows: Sequence[JsonMapping], timeout: float = 10.0) -> None:
        """Let the background work finish (bounded), tell the provider the conversation ended, then
        shut it down. Once."""
        if self._closed:
            return
        self._closed = True
        with self._lock:
            pending = list(self._pending)
        for future in pending:
            try:
                future.result(timeout=timeout)
            except Exception:  # a stalled or failed sync must not hold the close
                logger.warning("memory provider %r: a background sync did not finish", self.provider.name)
        self._pool.shutdown(wait=False)
        try:
            self.ended(rows)
        finally:
            self._shutdown()


def watching(memory: Memory | None, ctx: ToolContext) -> ToolContext:
    return ctx if memory is None else memory.watching(ctx)


def conversation(rows: Sequence[JsonMapping]) -> list[JsonObject]:
    """The rows as a provider is given them (the caller passes `Transcript.written()`: each user's
    message as they wrote it, no recall fenced on)."""
    given = []
    for row in rows:
        item = dict(row)
        if isinstance(metadata := item.get("display_metadata"), Mapping):
            item["display_metadata"] = {k: v for k, v in metadata.items()
                                        if k not in ("display_text", "plugin_card", "withheld_prompt")}
        given.append(item)
    return given


@dataclass(frozen=True, slots=True)
class _Mirror:
    """The tool hooks of a conversation with a provider: the plugin hooks it had, plus the mirror of
    committed `memory` writes (it sees the call's id, which a handler does not)."""

    memory: Memory
    inner: ToolHooks | None

    def before(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any]) -> tuple[Any, str]:
        return self.inner.before(session_id, call_id, name, args) if self.inner is not None else (None, "")

    def start(self, event: ToolStart) -> None:
        if self.inner is not None:
            self.inner.start(event)

    def after(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any], result: str, status: str,
              duration_ms: int) -> str | None:
        if name == "memory":
            self.memory.mirror(result, args, call_id)
        if self.inner is None:
            return None
        return self.inner.after(session_id, call_id, name, args, result, status, duration_ms)


def _entry(outcome: JsonMapping, field: str | None, n: int | None, *, after: bool = False) -> str:
    """The entry an operation changed, as the store reported it: before the change, or (*after*) a
    patch's result. *n* is the operation's number in a batch."""
    if field is None:
        return ""
    if n is None:
        found = outcome.get(f"{field}_entry_after" if after else f"{field}_entry")
        if found is None and field == "patched" and not after:
            found = outcome.get("patched_entry_before")
    else:
        table = outcome.get(f"{field}_entries_after" if after else f"{field}_entries")
        found = next((v for k, v in table.items() if str(k) == str(n)), None) if isinstance(table, Mapping) else None
    return found if isinstance(found, str) else ""


def _walk(value: object, fix: Callable[[str], str]) -> object:
    if isinstance(value, str):
        return value if not value or value.startswith("data:") else fix(value)
    if isinstance(value, Mapping):
        return {key: "[redacted]" if item is not None and is_secret_field_name(str(key)) else _walk(item, fix)
                for key, item in value.items()}
    if isinstance(value, list | tuple):
        items = [_walk(item, fix) for item in value]
        return tuple(items) if isinstance(value, tuple) else items
    return value


def _schema(raw: object) -> tuple[str, JsonObject] | None:
    """A provider's tool schema (bare or in its `{"type": "function"}` wrapper) and its name; None when
    it names no tool."""
    schema = as_object(raw)
    if schema is not None and schema.get("type") == "function":
        schema = as_object(schema.get("function"))
    name = schema.get("name") if schema is not None else None
    return (name, dict(schema)) if schema is not None and isinstance(name, str) and name else None


# --- what the user is shown --------------------------------------------------------------------

_OPEN, _CLOSE = "<memory-context>", "</memory-context>"


class RecallScrubber:
    """A streamed reply as the user is shown it: a recalled-context block the model echoed back (an
    opening tag on its own line through the closing tag) is dropped, also when a tag is split
    across deltas; the tag mentioned inside prose stays. An unterminated block drops its tail."""

    def __init__(self) -> None:
        self._held, self._inside, self._at_line_start = "", False, True

    def feed(self, text: str) -> str:
        buf, shown = self._held + text, list[str]()
        self._held = ""
        while buf:
            if self._inside:
                at = buf.lower().find(_CLOSE)
                if at < 0:
                    keep = _partial(buf, _CLOSE)
                    self._held = buf[len(buf) - keep:] if keep else ""
                    break
                buf, self._inside = buf[at + len(_CLOSE):], False
                continue
            at = self._opening(buf)
            if at < 0:
                keep = self._unsure(buf)
                self._show(shown, buf[:len(buf) - keep])
                self._held = buf[len(buf) - keep:] if keep else ""
                break
            self._show(shown, buf[:at])
            buf, self._inside = buf[at + len(_OPEN):], True
        return "".join(shown)

    def flush(self) -> str:
        tail = "" if self._inside else self._held
        self._held, self._inside = "", False
        return tail

    def _opening(self, buf: str) -> int:
        lower, at = buf.lower(), buf.lower().find(_OPEN)
        while at >= 0:
            end = at + len(_OPEN)
            if self._line_start_after(buf[:at]) and end < len(buf) and buf[end] in "\r\n":
                return at
            at = lower.find(_OPEN, at + 1)
        return -1

    def _unsure(self, buf: str) -> int:
        """How much of *buf*'s end may still turn out to open a block."""
        if buf.lower().endswith(_OPEN) and self._line_start_after(buf[:-len(_OPEN)]):
            return len(_OPEN)
        return _partial(buf, _OPEN)

    def _line_start_after(self, text: str) -> bool:
        _head, newline, tail = text.rpartition("\n")
        return not tail.strip() and (bool(newline) or self._at_line_start)

    def _show(self, shown: list[str], text: str) -> None:
        if text:
            shown.append(text)
            self._at_line_start = self._line_start_after(text)


def _partial(buf: str, tag: str) -> int:
    """The longest end of *buf* that begins *tag* (case-insensitive), shorter than the tag."""
    lower = buf.lower()
    return next((n for n in range(min(len(lower), len(tag) - 1), 0, -1) if tag.startswith(lower[-n:])), 0)


def fence_reply(text: str) -> str:
    """A finished reply as the user is shown it (`RecallScrubber`); unchanged text comes back as is."""
    if not text:
        return text
    scrubber = RecallScrubber()
    shown = scrubber.feed(text) + scrubber.flush()
    return text if shown == text else shown.strip()


def shown(sink: EventSink, notices: Sequence[Event] = ()) -> EventSink:
    """*sink* told *notices* first, then the turn's events with every reply's deltas scrubbed
    (`RecallScrubber`); text held back at a tag's edge goes out before the next other event."""
    for notice in notices:
        sink(notice)
    scrubber = RecallScrubber()

    def emit(event: Event) -> None:
        if isinstance(event, TextDelta):
            if text := scrubber.feed(event.text):
                sink(TextDelta(text))
            return
        if not isinstance(event, ReasoningDelta) and (tail := scrubber.flush()):
            sink(TextDelta(tail))
        sink(event)

    return emit
