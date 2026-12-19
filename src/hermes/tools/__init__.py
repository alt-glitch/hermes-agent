"""Tools: what the model may call, pinned per conversation, and running one call.

- `registry.types`: `ToolSpec` (one tool as a row), `SurfaceContext` (what a surface build reads),
  `ToolContext` (what a handler reads), `ToolOutcome` and `Status`, `Provisioner`, `Mutation` and
  `Mutations` (told before a tool changes files: the agent's checkpoints).
- `registry`: the built-in spec table and the toolset table, as data.
- `registry.surface`: `ToolSurface`, the `tools[]` of one conversation, built once and pinned.
- `registry.dispatch`: `normalize` (the name the transcript records), `run_tool` (one call, one result) and
  `fit_batch` (a batch's results within its room).
- `registry.rounds`: which calls of one reply run together (`plan_round` over each call's `call_access`).
- `registry.tool_search`: tool_search / tool_describe / tool_call over the deferred tools.
- `specs/`: each family's spec rows, availability checks and per-surface renders; schemas as JSON.
- `questions.types`: questions a tool puts to the user (`Approval`, `Clarify`, `Secret`) and their replies.
- `questions.clarify`: the clarify tool, which asks through `ToolContext.ask`.
- `knowledge.threats`: the injection screen for text that enters the system prompt (context files, SOUL.md,
  memory entries).
- `files/`, `exec/`, `skills/`, `todo/`, `memory/`: the handler families.
"""

from hermes.tools.knowledge.skills.sync import ensure_bundled as sync_bundled_skills
from hermes.tools.knowledge.todo.handler import restore_from as restore_todos
from hermes.tools.questions.types import (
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
from hermes.tools.registry.dispatch import after_hooks, fit_batch, normalize, result_chars
from hermes.tools.registry.dispatch import run as run_tool
from hermes.tools.registry.rounds import access as call_access
from hermes.tools.registry.rounds import plan as plan_round
from hermes.tools.registry.spillover import Budget
from hermes.tools.registry.surface import ToolSurface
from hermes.tools.registry.surface import build as build_surface
from hermes.tools.registry.types import (
    Answered,
    ConversationState,
    DelegationSchema,
    DeniedBy,
    ImagePart,
    Mutation,
    Mutations,
    NoProvisioner,
    Part,
    PluginPage,
    PluginPages,
    PluginTerminal,
    PluginTerminals,
    Provisioner,
    Ran,
    Status,
    SurfaceContext,
    TextPart,
    ToolContext,
    ToolHooks,
    ToolOutcome,
    ToolSpec,
)
from hermes.tools.registry.verdict import throttled, write_landed

__all__ = [
    "Answered",
    "Approval",
    "ApprovalReply",
    "Asker",
    "Budget",
    "Clarify",
    "ClarifyQuestion",
    "ClarifyReply",
    "ConversationState",
    "Decision",
    "DelegationSchema",
    "DeniedBy",
    "ImagePart",
    "Mutation",
    "Mutations",
    "NoProvisioner",
    "NoReply",
    "Outcome",
    "Part",
    "PluginPage",
    "PluginPages",
    "PluginTerminal",
    "PluginTerminals",
    "Provisioner",
    "Question",
    "Ran",
    "Reply",
    "Secret",
    "SecretReply",
    "Status",
    "SurfaceContext",
    "TextPart",
    "ToolContext",
    "ToolHooks",
    "ToolOutcome",
    "ToolSpec",
    "ToolSurface",
    "after_hooks",
    "build_surface",
    "call_access",
    "fit_batch",
    "normalize",
    "plan_round",
    "restore_todos",
    "result_chars",
    "run_tool",
    "sync_bundled_skills",
    "throttled",
    "write_landed",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "a2a",
    "approval",
    "bots",
    "browser",
    "connectors",
    "delegation",
    "desktop",
    "device",
    "discord",
    "exec",
    "files",
    "kanban",
    "knowledge",
    "mcp",
    "media",
    "net",
    "packages",
    "preview",
    "questions",
    "registry",
    "runtime",
    "scheduling",
    "shell_hooks",
    "specs",
    "toolsets",
    "web",
    "xai_access",
]
