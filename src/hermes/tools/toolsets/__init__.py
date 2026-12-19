"""Toolsets: named groups of tools, which of them a platform and a session get, and `hermes tools`.

- `table.json`: the toolset rows (`main`'s, as data), the configurable checklist, default-off and
  platform-scoped toolsets, the platforms and their composites, the bundled plugin toolsets.
- `table`: `Table` (load it once per use) and the set algebra: `resolve`, `known`, `grants`, `select`.
- `platforms`: `platform_toolsets` (what config.yaml gives a platform) and `Facts` (xAI credentials,
  plugin MCP servers).
- `session_selection`: `selection` (one session's enabled and disabled lists) and the client-surface fold-in.
- `commands`: `hermes tools list | enable | disable | --summary`, text out, one locked config write;
  `saved_warnings`, what `hermes config check` says about a saved `platform_toolsets`.
"""
from hermes.tools.toolsets.commands import (
    Stripped,
    change,
    label,
    list_text,
    platform_error,
    rows,
    saved_warnings,
    stripped,
    summary_text,
)
from hermes.tools.toolsets.platforms import Facts, platform_toolsets, saved_list, string_list
from hermes.tools.toolsets.session_selection import (
    CLIENT_SURFACE_TOOLSETS,
    GUI_TOOLSETS,
    ONESHOT_DISABLED,
    Selection,
    selection,
)
from hermes.tools.toolsets.table import CORE_TOOLS, Platform, PluginToolset, Table, Toolset

__all__ = [
    "CLIENT_SURFACE_TOOLSETS",
    "CORE_TOOLS",
    "GUI_TOOLSETS",
    "ONESHOT_DISABLED",
    "Facts",
    "Platform",
    "PluginToolset",
    "Selection",
    "Stripped",
    "Table",
    "Toolset",
    "change",
    "label",
    "list_text",
    "platform_error",
    "platform_toolsets",
    "rows",
    "saved_list",
    "saved_warnings",
    "selection",
    "string_list",
    "stripped",
    "summary_text",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["commands"]
