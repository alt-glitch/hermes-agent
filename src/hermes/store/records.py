"""Typed rows of `state.db`. Built once where the data enters; the store writes them as they are."""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from hermes.core.json import JsonMapping, JsonObject


def tool_marker(text: object) -> bool:
    """Old templates stored a bare [tool.name] next to a tool call."""
    return isinstance(text, str) and re.fullmatch(r"\[[A-Za-z_][A-Za-z0-9_.-]*\]", text.strip()) is not None


@dataclass(frozen=True, slots=True)
class SessionRecord:
    id: str
    source: str                        # "oneshot", "cli", "telegram", ...
    model: str
    started_at: float                  # unix seconds
    cwd: str | None                    # None: no directory stamped (`main`'s `/new`)
    profile_name: str
    user_id: str | None
    system_prompt: str                 # stored once in `system_prompts`, referenced by hash
    tool_surface: str                  # the pinned tools[] document, stored the same way
    billing_provider: str
    billing_base_url: str
    model_config: JsonMapping = field(default_factory=dict)
    parent_session_id: str | None = None   # the session this one continues (compression)
    chat: ChatColumns | None = None    # the messaging chat a gateway session belongs to
    cron: tuple[str, str] | None = None   # scheduler job and execution id of a run
    project: str | None = None
    reasoning: str | None = None

    def config(self) -> JsonObject:
        values = dict(self.model_config)
        if self.reasoning:
            values["_reasoning"] = effort_pin(self.model, self.billing_provider, self.reasoning)
        return values


def effort_pin(model: str, provider: str, level: str) -> JsonObject:
    return {"model": model, "provider": provider, "level": level}


def pinned_effort(config: JsonMapping, model: str | None, provider: str | None) -> str | None:
    """Never apply a previous model's override to another route, even after external edits."""
    value = config.get("_reasoning")
    if isinstance(value, dict) and value.get("model") == model and value.get("provider") == (provider or ""):
        level = value.get("level")
        if isinstance(level, str) and level:
            return level
    return None


@dataclass(frozen=True, slots=True)
class ChatColumns:
    """Where a messaging conversation lives, as the gateway names it (`sessions` columns)."""

    session_key: str | None = None
    chat_id: str | None = None
    chat_type: str | None = None       # dm, group, channel, thread
    thread_id: str | None = None
    display_name: str | None = None
    origin: JsonMapping | None = None   # `origin_json`: the delivery origin as the gateway records it


def decode_metadata(raw: str | None) -> JsonObject | None:
    """A stored JSON object; anything else (not JSON, not an object) is no metadata."""
    try:
        value = json.loads(raw) if raw else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


@dataclass(frozen=True, slots=True)
class MessageRecord:
    """One transcript row in the persisted (OpenAI chat) shape."""

    role: str                          # "user", "assistant", "tool"
    content: str | None
    timestamp: float
    tool_calls: tuple[Mapping[str, Any], ...] = ()
    tool_call_id: str | None = None
    tool_name: str | None = None
    finish_reason: str | None = None
    reasoning: str | None = None
    uid: str | None = None             # stable message id; the store mints one when None
    token_count: int | None = None     # on a reply: the prompt + completion tokens of the call that made it
    summary: bool = False              # the row carries a compaction summary (`_compressed_summary`)
    reasoning_content: str | None = None
    reasoning_details: tuple[Mapping[str, Any], ...] = ()   # opaque reasoning the provider wants back
    api_content: str | None = None     # what the model is sent when it differs from `content` (shown)
    display_kind: str | None = None    # `failed_turn`, `hidden`, `steer`, ...: how a client shows the row
    # `display_metadata`, a JSON object `main` reads by named keys and keeps others of: this build keeps
    # message parts and tool outcomes there (`hermes_parts`, `hermes.agent.conversation.codec`).
    display_metadata: JsonObject | None = None

    @property
    def in_context(self) -> bool:
        """A failed-turn notice belongs only to the displayed history."""
        return self.display_kind != "failed_turn"


@dataclass(frozen=True, slots=True)
class UsageDelta:
    """What one model call adds to the session's counters."""

    api_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    reasoning_tokens: int = 0
    cache_write_tokens: int = 0


@dataclass(frozen=True, slots=True)
class UsageAnchor:
    """Provider usage for a verified prefix of the stored message sequence."""

    prompt: int
    completion: int
    rows: int


@dataclass(frozen=True, slots=True)
class StoredSession:
    """A session as stored: what it was opened with, its pinned prompt and tools[], its rows."""

    id: str
    source: str
    model: str | None
    cwd: str | None
    system_prompt: str
    tool_surface: str                  # the pinned tools[] document
    messages: tuple[MessageRecord, ...]
    started_at: float | None = None
    provider: str | None = None        # `sessions.billing_provider`: the provider the conversation ran on
    usage_anchor: UsageAnchor | None = None
    preloaded_skills: str = ""
    reasoning: str | None = None
    billing_base_url: str | None = None
    stable_prompt_chars: int = 0       # the prompt's stable head, its own cache breakpoint (0: none recorded)

    def replay(self) -> tuple[list[MessageRecord], UsageAnchor | None]:
        """Repair only the model's history. Preserve the displayed rows and any exact API bytes."""
        sent: list[MessageRecord] = []
        anchor = self.usage_anchor
        for row in self.messages:
            if not row.in_context:
                continue
            if row.role == "assistant" and row.tool_calls and tool_marker(row.content):
                if anchor and len(sent) < anchor.rows and row.api_content is None:
                    anchor = None
                row = replace(row, content="")
            sent.append(row)
        return sent, anchor


@dataclass(frozen=True, slots=True)
class CompactionGuard:
    """What holds automatic compaction back, kept on the session row so a new process honours it."""

    cooldown_until: float = 0.0        # unix seconds; no summary is asked for before then
    cooldown_error: str = ""
    ineffective: int = 0               # compactions the provider said did not get under the trigger
    recovery_deadline: float = 0.0     # unix seconds; when the tripped breaker allows one probe
