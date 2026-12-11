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
"""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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
    from hermes.tools.registry.dispatch import normalize
    from hermes.tools.registry.dispatch import run as run_tool
    from hermes.tools.registry.surface import ToolSurface
    from hermes.tools.registry.surface import build as build_surface
    from hermes.tools.registry.types import (
        ConversationState,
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
        ToolHooks,
        ToolOutcome,
        ToolSpec,
        wire_part,
    )
    from hermes.tools.untrusted import wrap as wrap_untrusted

# Each public name and where it lives. Imported on first use (PEP 562): `import hermes.tools.knowledge.skills` must not
# pay for the dispatcher and the model layer behind it (start-up budget, `test_tools_import_cost.py`).
_ASK = ("Approval", "ApprovalReply", "Asker", "Clarify", "ClarifyQuestion", "ClarifyReply", "Decision", "NoReply",
        "Outcome", "Question", "Reply", "Secret", "SecretReply")
_TYPES = ("ConversationState", "ImagePart", "Mutation", "Mutations", "NoProvisioner", "Part", "Provisioner",
          "ProvisioningUnavailable", "Status", "SurfaceContext", "TextPart", "ToolContext", "ToolHooks", "ToolOutcome",
          "ToolSpec", "wire_part")
_LAZY: dict[str, tuple[str, str]] = {
    **{name: ("hermes.tools.questions.types", name) for name in _ASK},
    **{name: ("hermes.tools.registry.types", name) for name in _TYPES},
    "normalize": ("hermes.tools.registry.dispatch", "normalize"),
    "run_tool": ("hermes.tools.registry.dispatch", "run"),
    "sync_bundled_skills": ("hermes.tools.knowledge.skills.sync", "ensure_bundled"),
    "ToolSurface": ("hermes.tools.registry.surface", "ToolSurface"),
    "build_surface": ("hermes.tools.registry.surface", "build"),
    "restore_todos": ("hermes.tools.knowledge.todo.handler", "restore_from"),
    "wrap_untrusted": ("hermes.tools.untrusted", "wrap"),
}


def __getattr__(name: str) -> object:
    target = _LAZY.get(name)
    if target is None and name in __all__:  # a public submodule
        return importlib.import_module(f"hermes.tools.{name}")
    if target is None:
        raise AttributeError(f"module 'hermes.tools' has no attribute {name!r}")
    value = getattr(importlib.import_module(target[0]), target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})


__all__ = [
    "Approval",
    "ApprovalReply",
    "Asker",
    "Clarify",
    "ClarifyQuestion",
    "ClarifyReply",
    "ConversationState",
    "Decision",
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
    "ToolHooks",
    "ToolOutcome",
    "ToolSpec",
    "ToolSurface",
    "build_surface",
    "normalize",
    "restore_todos",
    "run_tool",
    "sync_bundled_skills",
    "wire_part",
    "wrap_untrusted",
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
    "web",
]
