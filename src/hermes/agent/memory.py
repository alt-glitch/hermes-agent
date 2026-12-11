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
- `shutdown` on close, once the background work is done (bounded).
A provider that raises is logged and skipped: memory is never worth failing a turn over.
Not wired yet (`main` has them): `on_memory_write` (built-in memory writes mirrored), `on_pre_compress`
(the summariser's memory context), `on_delegation`, `on_session_end`, the unavailable-provider notice,
secrets redacted from what a provider is given, and a reply's echoed recall scrubbed from what is shown.

The class shape is this build's own (the plugin API is not a contract); loading a provider by name
(`memory.provider`) is the plugin host's job, which hands the instance to `SessionOptions.memory`.
"""
from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from hermes.agent.notices import Kind, Notice, render
from hermes.tools import ToolContext, ToolSpec, ToolSurface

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


class MemoryProvider:
    """Override what the provider does; every hook defaults to doing nothing."""

    name = "memory"

    def is_available(self) -> bool:
        return True

    def initialize(self, session_id: str, **kwargs: Any) -> None:
        """Once, when a conversation opens with this provider (`platform`, `cwd`, `model`)."""

    def system_prompt_block(self) -> str:
        return ""

    def tool_schemas(self) -> Sequence[Mapping[str, Any]]:
        """`{"name", "description", "parameters"}` each (the wrapped `{"type": "function", ...}` form is
        accepted too)."""
        return ()

    def handle_tool_call(self, name: str, args: Mapping[str, Any], **kwargs: Any) -> str:
        raise NotImplementedError(name)

    def on_turn_start(self, turn: int, message: str, **kwargs: Any) -> None:
        """`model`, `previous_message`."""

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        return ""

    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        pass

    def sync_turn(self, user: str, assistant: str, *, session_id: str = "") -> None:
        pass

    def shutdown(self) -> None:
        pass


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


class Memory:
    """One conversation's provider: every call guarded, the after-turn work on one background thread."""

    def __init__(self, provider: MemoryProvider, session_id: str) -> None:
        self.provider, self.session_id = provider, session_id
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="memory-sync")
        self._pending: list[Future[None]] = []
        self._lock = threading.Lock()

    def _guarded[T](self, hook: str, call: Callable[[], T], default: T) -> T:
        try:
            return call()
        except Exception:
            logger.warning("memory provider %r: %s failed", self.provider.name, hook, exc_info=True)
            return default

    def with_tools(self, surface: ToolSurface) -> ToolSurface:
        """*surface* with the provider's tools after its own (a name already there is skipped)."""
        tools, specs = list(surface.tools), dict(surface.specs)
        for raw in self._guarded("tool_schemas", lambda: tuple(self.provider.tool_schemas()), ()):
            schema = _schema(raw)
            if schema is None or schema["name"] in surface.names or schema["name"] in _CORE_TOOLS_GUARD \
                    or schema["name"] in specs:
                continue
            tools.append({"type": "function", "function": schema})
            specs[schema["name"]] = ToolSpec(schema["name"], "memory", schema, handler=self._handler(schema["name"]))
        return replace(surface, tools=tuple(tools), specs=MappingProxyType(specs))

    def _handler(self, name: str) -> Callable[[dict[str, Any], ToolContext], str]:
        def handle(args: dict[str, Any], _ctx: ToolContext) -> str:
            return self.provider.handle_tool_call(name, args)
        return handle

    def block(self) -> str:
        return self._guarded("system_prompt_block", self.provider.system_prompt_block, "") or ""

    def turn_started(self, turn: int, query: str, *, model: str, previous: str) -> str:
        """The fenced recall for this turn's message ("" when nothing was recalled)."""
        self._guarded("on_turn_start", lambda: self.provider.on_turn_start(
            turn, query, model=model, previous_message=previous), None)
        if trivial(query):
            return ""
        return fenced(self._guarded("prefetch", lambda: self.provider.prefetch(query, session_id=self.session_id),
                                    "") or "")

    def turn_answered(self, user: str, assistant: str) -> None:
        """In the background: the turn to the provider, then the next prefetch keyed on it."""
        if not (user.strip() and assistant.strip()):
            return

        def sync() -> None:
            self._guarded("sync_turn", lambda: self.provider.sync_turn(user, assistant, session_id=self.session_id),
                          None)
            if not trivial(user):
                self._guarded("queue_prefetch",
                              lambda: self.provider.queue_prefetch(user, session_id=self.session_id), None)

        with self._lock:
            self._pending = [f for f in self._pending if not f.done()]
            self._pending.append(self._pool.submit(sync))

    def close(self, timeout: float = 10.0) -> None:
        """Let the background work finish (bounded), then shut the provider down."""
        with self._lock:
            pending = list(self._pending)
        for future in pending:
            try:
                future.result(timeout=timeout)
            except Exception:  # a stalled or failed sync must not hold the close
                logger.warning("memory provider %r: a background sync did not finish", self.provider.name)
        self._pool.shutdown(wait=False)
        self._guarded("shutdown", self.provider.shutdown, None)


def _schema(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    if raw.get("type") == "function" and isinstance(raw.get("function"), Mapping):
        raw = raw["function"]
    assert isinstance(raw, Mapping)
    name = raw.get("name")
    return dict(raw) if isinstance(name, str) and name else None
