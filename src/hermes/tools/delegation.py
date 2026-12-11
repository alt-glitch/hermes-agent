"""delegate_task: the handler hands the call to the conversation's delegation (`ToolContext.delegate`),
which the agent layer owns: children are conversations of their own."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hermes.tools.registry.dispatch import tool_error
from hermes.tools.registry.types import ToolContext


def delegate_task(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if ctx.delegate is None:
        return tool_error("delegate_task requires a parent agent context.")
    return ctx.delegate(args, ctx)
