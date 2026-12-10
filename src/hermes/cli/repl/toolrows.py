"""The line a tool call gets while it runs and the row it leaves when it finishes."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.model import ToolCall

_EMOJI = {"terminal": "💻"}
_DEFAULT_EMOJI = "⚡"


def progress_line(call: ToolCall) -> str | None:
    try:
        args = json.loads(call.arguments or "{}")
    except ValueError:
        args = {}
    emoji = _EMOJI.get(call.name, _DEFAULT_EMOJI)
    if call.name == "terminal" and isinstance(args, dict) and args.get("command"):
        return f"{emoji} $ {' '.join(str(args['command']).split())}"
    return f"{emoji} {call.name}"
