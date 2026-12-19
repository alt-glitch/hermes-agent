"""Hook events and answers. The composition rule of each event is in `_internal.hooks`' docstring and `EVENTS`."""

from hermes_plugin._internal.hooks import (
    CONTRIBUTE,
    EVENTS,
    GATE,
    NOTIFY,
    TRANSFORM,
    ApprovalRequest,
    ApprovalResponse,
    Asked,
    Block,
    Client,
    CuratorEnd,
    ModelRequest,
    ModelResponse,
    QuestionClose,
    QuestionOpen,
    Rewrite,
    SessionEnd,
    SessionStart,
    StreamStart,
    SubagentEnd,
    SubagentStart,
    ToolAfter,
    ToolBefore,
    ToolStart,
    TurnEnd,
    TurnStart,
    Usage,
)

__all__ = [
    "CONTRIBUTE", "EVENTS", "GATE", "NOTIFY", "TRANSFORM", "ApprovalRequest", "ApprovalResponse", "Asked", "Block",
    "Client", "CuratorEnd", "ModelRequest", "ModelResponse", "QuestionClose", "QuestionOpen", "Rewrite", "SessionEnd",
    "SessionStart", "StreamStart", "SubagentEnd", "SubagentStart", "ToolAfter", "ToolBefore", "ToolStart", "TurnEnd",
    "TurnStart", "Usage",
]
