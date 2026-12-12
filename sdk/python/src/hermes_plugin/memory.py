"""Memory backends supplied by an enabled plugin's `[[backend]]` factory.

The host asks for a fresh provider for each session. Never keep a shared
current session or credentials in module state. A short-lived instance may
also be created for a configuration or availability check.
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Literal, NewType

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
type JsonMapping = Mapping[str, JsonValue]
MemorySessionId = NewType("MemorySessionId", str)
"""An opaque conversation ID from Hermes. The original callbacks accept "" for an absent ID."""


def is_core_memory_provider(name: str | None) -> bool:
    """Names that mean no external provider, even if a plugin claims the name."""
    return (name or "").strip().lower() in ("", "default", "builtin", "built-in", "none")


ProfileDirectory = NewType("ProfileDirectory", str)
"""The published profile directory as an absolute path string."""


class MemoryProvider:
    """Override what the provider does; every hook defaults to doing nothing."""

    name = "memory"
    # Opt into v2 only if EVERY successful on_pre_compress call means the
    # direct evidence was durably saved. Raise on failure, even for an empty
    # summary. Providers may also accept the keyword require_checkpoint.
    pre_compress_checkpoint_api_version = 1

    def configure(self, settings: Mapping[str, object]) -> None:
        """This provider's own profile settings, before the availability probe."""

    def is_available(self) -> bool:
        return True

    def unavailable_reason(self) -> str:
        """Why `is_available` is false, in a sentence the user is shown ("" when there is no hint)."""
        return ""

    def on_profile_created(self, profile_name: str, hermes_home: ProfileDirectory) -> None:
        """Set up profile-specific state after publication. No session is open."""

    def on_profile_renamed(self, old_name: str, new_name: str, hermes_home: ProfileDirectory) -> None:
        """Move state keyed by the previous name. The new home already exists."""

    def initialize(self, session_id: MemorySessionId, **kwargs: object) -> None:
        """Called once with `platform`, `cwd`, and `model`. A delegated child requiring
        checkpoints also receives `agent_context="subagent"` and `parent_session_id`.
        The child instance receives only checkpoint and shutdown callbacks after initialization.
        """

    def system_prompt_block(self) -> str:
        return ""

    def tool_schemas(self) -> Sequence[JsonMapping]:
        """`{"name", "description", "parameters"}` each (the wrapped `{"type": "function", ...}` form is
        accepted too)."""
        return self.get_tool_schemas()

    def get_tool_schemas(self) -> Sequence[JsonMapping]:
        """The original public spelling, for providers ported from register(ctx)."""
        return ()

    def handle_tool_call(self, name: str, args: JsonMapping, **kwargs: object) -> str:
        raise NotImplementedError(name)

    def on_turn_start(self, turn: int, message: str, **kwargs: object) -> None:
        """`model`, `previous_message`."""

    def prefetch(self, query: str, *, session_id: MemorySessionId | Literal[""] = "") -> str:
        return ""

    def queue_prefetch(self, query: str, *, session_id: MemorySessionId | Literal[""] = "") -> None:
        pass

    def sync_turn(self, user: str, assistant: str, *, session_id: MemorySessionId | Literal[""] = "") -> None:
        pass

    def on_memory_write(self, action: str, target: str, content: str, metadata: JsonMapping) -> None:
        """A committed built-in memory write: *action* add / replace / remove, *target* memory or user.
        *metadata*: `write_origin`, `execution_context`, `session_id`, `platform`, `tool_name`,
        `task_id`, `tool_call_id`, and `old_text` / `previous_content` where an entry changed."""

    def on_pre_compress(self, messages: Sequence[JsonMapping]) -> str:
        """The rows about to be compacted; what to keep from them, for the summarizer ("" for nothing)."""
        return ""

    def on_delegation(self, task: str, result: str, *, child_session_id: MemorySessionId | Literal[""] = "") -> None:
        """A delegated child finished *task* with *result*."""

    def on_session_end(self, messages: Sequence[JsonMapping]) -> None:
        """The conversation is over (or its rows left with a compaction): extract what is worth keeping."""

    def shutdown(self) -> None:
        pass


class Registration:
    """Capture exactly one public memory provider from a ported register(ctx) function."""

    def __init__(self) -> None:
        self.provider: MemoryProvider | None = None

    def register_memory_provider(self, provider: MemoryProvider) -> None:
        if self.provider is not None:
            raise ValueError("A memory factory must register only one provider.")
        self.provider = provider


def registered(register: Callable[[Registration], None]) -> MemoryProvider:
    """Use in an explicit factory: return registered(register). No package is discovered or imported."""
    ctx = Registration()
    register(ctx)
    if ctx.provider is None:
        raise ValueError("The plugin did not register a memory provider.")
    return ctx.provider
