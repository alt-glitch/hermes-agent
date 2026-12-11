"""How a tool call reads on a progress line, before it has a result (`main`'s wording).

- `_calls`: `preview(tool, args, limit)` (the few words beside a tool's name), `labels` and
  `ToolLabel` (what a bridged, MCP or connector call shows), `emoji`, `shown_args` (arguments with
  typed browser text masked), `english` (the catalog entries in English), `cut`.
- `_shell`: `summarize_shell`, a shell command's working parts on one line.
- `_typed`: `mask_typed`, a `browser_exec` snippet with the values it types masked.
- `emoji.json`: each stock tool's emoji (content, from `main`'s tool rows).
"""

from hermes.tools.preview._calls import (
    DEFAULT_EMOJI,
    PRIMARY,
    Strings,
    ToolLabel,
    app_title,
    cut,
    emoji,
    english,
    labels,
    preview,
    shown_args,
)
from hermes.tools.preview._shell import summarize_shell
from hermes.tools.preview._typed import mask_typed

__all__ = [
    "DEFAULT_EMOJI", "PRIMARY", "Strings", "ToolLabel", "app_title", "cut", "emoji", "english", "labels", "mask_typed",
    "preview", "shown_args", "summarize_shell",
]
