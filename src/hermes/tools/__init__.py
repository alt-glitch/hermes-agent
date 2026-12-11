"""Tools: what the model may call, pinned per conversation, and running one call.

- `registry.types`: `ToolSpec` (one tool as a row), `SurfaceContext` (what a surface build reads),
  `ToolContext` (what a handler reads), `ToolOutcome` and `Status`, `Provisioner`, `Mutation` and
  `Mutations` (told before a tool changes files: the agent's checkpoints).
- `registry`: the built-in spec table and the toolset table, as data.
- `registry.surface`: `ToolSurface`, the `tools[]` of one conversation, built once and pinned.
- `registry.dispatch`: `normalize` (the name the transcript records) and `run_tool` (one call, one result).
- `registry.tool_search`: tool_search / tool_describe / tool_call over the deferred tools.
- `specs/`: each family's spec rows, availability checks and per-surface renders; schemas as JSON.
- `questions.types`: questions a tool puts to the user (`Approval`, `Clarify`, `Secret`) and their replies.
- `questions.clarify`: the clarify tool, which asks through `ToolContext.ask`.
- `knowledge.threats`: the injection screen for text that enters the system prompt (context files, SOUL.md,
  memory entries).
- `files/`, `exec/`, `skills/`, `todo/`, `memory/`: the handler families.
- `untrusted`: `wrap`, outside text a tool returned marked as data (`<untrusted_tool_result>`).

The root holds the types every caller shares and nothing heavier: a caller that runs or builds imports
`registry.dispatch` (`run`, `normalize`) or `registry.surface` (`ToolSurface`, `build`), so
`import hermes.tools.knowledge.skills` never pays for the dispatcher and the model layer behind it
(start-up budget, `test_tools_import_cost.py`).
"""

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
from hermes.tools.registry.types import (
    DONE,
    Cancelled,
    ConversationState,
    Denied,
    DeniedBy,
    Done,
    End,
    ErrorKind,
    Failed,
    ImagePart,
    Mutation,
    Mutations,
    NoProvisioner,
    Part,
    Provisioner,
    ProvisioningUnavailable,
    Status,
    SurfaceContext,
    TextPart,
    ToolContext,
    ToolError,
    ToolHooks,
    ToolOutcome,
    ToolSpec,
)

__all__ = [
    "DONE",
    "Approval",
    "ApprovalReply",
    "Asker",
    "Clarify",
    "ClarifyQuestion",
    "Cancelled",
    "ClarifyReply",
    "ConversationState",
    "Decision",
    "Denied",
    "DeniedBy",
    "Done",
    "End",
    "ErrorKind",
    "Failed",
    "ImagePart",
    "Mutation",
    "Mutations",
    "NoProvisioner",
    "NoReply",
    "Outcome",
    "Part",
    "Provisioner",
    "ProvisioningUnavailable",
    "Question",
    "Reply",
    "Secret",
    "SecretReply",
    "Status",
    "SurfaceContext",
    "TextPart",
    "ToolContext",
    "ToolError",
    "ToolHooks",
    "ToolOutcome",
    "ToolSpec",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "approval",
    "browser",
    "delegation",
    "desktop",
    "exec",
    "files",
    "knowledge",
    "mcp",
    "media",
    "net",
    "preview",
    "questions",
    "registry",
    "specs",
    "toolsets",
    "untrusted",
    "web",
]
