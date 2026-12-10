"""The tool layer's data: a tool is a `ToolSpec` row, a call is a `ToolCall`, and a handler is a
plain function `handler(args, ctx) -> str` that the registry imports on its first call.

Stdlib only, so building `tools[]` imports no handler module.
"""
from __future__ import annotations

import enum
import importlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from hermes_core.config.store import Config
    from hermes_core.home import Home

# "package.module:function", imported on first use; plugins and MCP pass a callable instead.
Ref = str | Callable[..., Any]


def resolve_ref(ref: Ref) -> Callable[..., Any]:
    if callable(ref):
        return ref
    module, _, name = ref.partition(":")
    return getattr(importlib.import_module(module), name)


@dataclass(frozen=True, slots=True)
class SurfaceContext:
    """What a surface build may look at. Parsed once by the caller; renders and availability
    predicates read only this (no environment, no config file, no network)."""

    platform: str                      # "cli", "telegram", ...
    model: str
    provider: str
    oneshot: bool                      # no later-result consumer (one-shot CLI, cron)
    config: Config
    environ: Mapping[str, str]
    enabled_toolsets: tuple[str, ...] | None = None   # None = the platform's default toolset
    disabled_toolsets: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """One tool. `schema` is `{"name", "description", "parameters"}` in wire key order.

    - `handler`: where the implementation lives; None while no lead has ported it yet (the call
      is answered with a "not available in this build" error, never silently dropped).
    - `available(ctx) -> bool`: cheap (env, config, `which`); None means always.
    - `render(schema, ctx) -> schema | None`: the per-surface schema; None drops the tool.
    - `deferred`: listed in the `tool_search` catalog instead of `tools[]`.
    - `parallel_safe`: may run concurrently with the other calls of the same round.
    """

    name: str
    toolset: str
    schema: Mapping[str, Any]
    handler: Ref | None = None
    available: Ref | None = None
    render: Ref | None = None
    deferred: bool = False
    parallel_safe: bool = False
    max_result_chars: int | None = None


@dataclass(frozen=True, slots=True)
class ToolCall:
    """One call the model made. `arguments` is the canonical JSON text sent back on the wire."""

    id: str
    name: str
    arguments: str


class Status(enum.Enum):
    """How a call ended. The transcript picks the wire shape and the synthetic wording from it."""

    OK = "ok"                          # the handler ran and returned
    ERROR = "error"                    # the handler ran and failed (its error text is the content)
    INVALID = "invalid"                # refused before the handler: bad JSON, missing arguments
    UNKNOWN_TOOL = "unknown_tool"      # no such tool on this surface or in the catalog
    NOT_RUN = "not_run"                # never started (stop, failed save): synthetic result
    OUTCOME_UNKNOWN = "outcome_unknown"  # started, result lost (stop while running): synthetic


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    """The one result a call gets: the text the model sees, and how it was produced."""

    content: str
    status: Status


@dataclass(slots=True)
class ConversationState:
    """Mutable state one conversation's tools share (read stamps for the stale-write guard,
    background processes, ...). Owned by the conversation, never global."""

    read_stamps: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolContext:
    """Everything a handler may use. Handlers read nothing ambient: no `os.environ`, no cwd."""

    home: Home
    cwd: Path                          # the conversation's working directory
    environ: Mapping[str, str]         # environment for child processes (TMPDIR already set)
    config: Config
    session_id: str
    platform: str
    state: ConversationState


class Handler(Protocol):
    def __call__(self, args: Mapping[str, Any], ctx: ToolContext) -> str: ...
