"""Resource resolution: where a tool or application is, and what state it is in.

`locate_command` (`core`), `git` (the usable-git guard), `app` and `availability` (MCP app
requirements), `known_dirs` (install locations outside PATH), `windows_package` (MSIX packages).
`system_tool` is `hermes_core.platform`'s.
"""

from hermes_core.platform import system_tool
from hermes_platform.resolver.core import LookupContext, locate_command

__all__ = ["LookupContext", "locate_command", "system_tool"]
