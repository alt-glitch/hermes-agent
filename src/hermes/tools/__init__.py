"""Tools: what the model may call, pinned per conversation, and running one call.

- `types`: `ToolSpec` (one tool as a row), `SurfaceContext` (what a surface build reads),
  `ToolContext` (what a handler reads), `ToolOutcome` and `Status`, `Provisioner`, `Mutation` and
  `Mutations` (told before a tool changes files: the agent's checkpoints).
- `registry`: the built-in spec table and the toolset table, as data.
- `surface`: `ToolSurface`, the `tools[]` of one conversation, built once and pinned.
- `dispatch`: `normalize` (the name the transcript records) and `run_tool` (one call, one result).
- `bridge`: tool_search / tool_describe / tool_call over the deferred tools.
- `specs/`: each family's spec rows, availability checks and per-surface renders; schemas as JSON.
- `ask`: questions a tool puts to the user (`Approval`, `Clarify`, `Secret`) and their replies.
- `clarify`: the clarify tool, which asks through `ToolContext.ask`.
- `threats`: the injection screen for text that enters the system prompt (context files, SOUL.md,
  memory entries).
- `files/`, `exec/`, `skills/`, `todo/`, `memory/`: the handler families.
"""

from hermes.tools.ask import (
    Approval,
    ApprovalReply,
    Asker,
    Clarify,
    ClarifyQuestion,
    ClarifyReply,
    Decision,
    NoReply,
    Outcome,
    Question,
    Reply,
    Secret,
    SecretReply,
)
from hermes.tools.dispatch import normalize
from hermes.tools.dispatch import run as run_tool
from hermes.tools.skills.sync import ensure_bundled as sync_bundled_skills
from hermes.tools.surface import ToolSurface
from hermes.tools.surface import build as build_surface
from hermes.tools.todo.handler import restore_from as restore_todos
from hermes.tools.types import (
    ConversationState,
    Mutation,
    Mutations,
    NoProvisioner,
    Provisioner,
    ProvisioningUnavailable,
    Status,
    SurfaceContext,
    ToolContext,
    ToolHooks,
    ToolOutcome,
    ToolSpec,
)

__all__ = [
    "Approval",
    "ApprovalReply",
    "Asker",
    "Clarify",
    "ClarifyQuestion",
    "ClarifyReply",
    "ConversationState",
    "Decision",
    "Mutation",
    "Mutations",
    "NoProvisioner",
    "NoReply",
    "Outcome",
    "Provisioner",
    "ProvisioningUnavailable",
    "Question",
    "Reply",
    "Secret",
    "SecretReply",
    "Status",
    "SurfaceContext",
    "ToolContext",
    "ToolHooks",
    "ToolOutcome",
    "ToolSpec",
    "ToolSurface",
    "build_surface",
    "normalize",
    "restore_todos",
    "run_tool",
    "sync_bundled_skills",
]
