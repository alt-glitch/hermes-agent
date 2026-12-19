"""The plugin host: finds a profile's plugins, keeps their on/off state, installs and removes them, and
turns what they declare into rows of Hermes' own registries. Plugins are written against `hermes_plugin`
(the SDK, `sdk/python`); nothing here is imported by a plugin.

- `runtime.discover`: plugin directories and their manifests, read without importing anything; `unloaded`, the
  note for an id that names a plugin written for the previous API.
- `installation.records`: `plugins/.install-metadata.json`, the installer's provenance rows (`main`'s format).
- `runtime.host`: `Plugins` (one profile's plugins in this process), `Entry`, `State`, `Lists`.
- `runtime.load`: `Activation`, importing one plugin under `hermes_plugins.*` the first time it is needed.
- `runtime.handle`: `PluginHandle`, the `hermes_plugin.Plugin` a plugin's code is handed.
- `runtime.call`: the one boundary every call into plugin code goes through (deadline, every exception).
- `runtime.sessions`: read-only session facts for plugins.
- `bindings.tools`: plugin tools as `ToolSpec` rows (`tool_specs`).
- `providers`: plugin model providers as rows of the model layer's table (`catalog`), and their transports.
- `installation.fetch`, `installation.catalog`, `installation.ops`: sources, the catalog and plugin management.
- `scope`: the plugins this version leaves out (`left_out`) and `main`'s core-era keys.
"""

import importlib
from typing import TYPE_CHECKING, Any

from hermes.plugins.bindings.env import mcp_servers

# Names load on first use: a process asks `has_any(home)` first, and a profile with no plugins never imports
# the rest of the host (or the SDK).
_WHERE = {
    "notify_curator": "bindings.hooks", "notify_session_end": "bindings.hooks",
    "create_with_memory": "bindings.profile_memory", "notify_memory_renamed": "bindings.profile_memory",
    "MemoryBinding": "bindings.memory", "bind_memory": "bindings.memory", "memory_sources": "bindings.memory",
    "MemoryBackend": "bindings.memory", "MemoryState": "bindings.memory", "memory_backends": "bindings.memory",
    "automation_blueprints": "bindings.blueprints", "platform_specs": "bindings.gateway",
    "delegation_rows": "bindings.delegation", "open_delegation": "bindings.delegation",
    "BoundTerminal": "bindings.terminal", "plugin_terminals": "bindings.terminal", "terminal_choices": "bindings.terminal",
    "plugin_pages": "bindings.pages",
    "skill_dirs": "bindings.skills", "profile_skill_dirs": "bindings.skills",
    "plugin_table": "bindings.tools",
    "tool_specs": "bindings.tools", "plugin_toolsets": "bindings.tools", "prompt_sections": "bindings.prompt",
    "Failed": "runtime.call", "CatalogEntry": "installation.catalog", "catalog_entry": "installation.catalog",
    "Origin": "runtime.discover",
    "has_any": "runtime.discover", "unloaded": "runtime.discover", "previous_api": "runtime.discover",
    "previous_api_notice": "runtime.discover", "FetchError": "installation.fetch", "Source": "installation.fetch",
    "Entry": "runtime.host",
    "Lists": "runtime.host",
    "Plugins": "runtime.host", "State": "runtime.host", "Phase": "runtime.load", "Unavailable": "runtime.load",
    "PluginOpError": "installation.ops",
    "disable": "installation.ops", "enable": "installation.ops", "install": "installation.ops",
    "remove": "installation.ops", "repair": "installation.ops", "update": "installation.ops",
    "CatalogPin": "installation.records", "Record": "installation.records",
    "left_out": "scope", "left_out_command": "scope", "left_core_hint": "runtime.discover",
    "plugin_commands": "bindings.slash",
    "prepare_at_start": "installation.prepared", "prepare_every_profile": "installation.prepared",
    "enable_defaults_at_start": "installation.defaults",
}

__all__ = [
    "BoundTerminal",
    "CatalogEntry",
    "CatalogPin",
    "Entry",
    "Failed",
    "FetchError",
    "Lists",
    "MemoryBackend",
    "MemoryBinding",
    "MemoryState",
    "Origin",
    "Phase",
    "PluginOpError",
    "Plugins",
    "Record",
    "Source",
    "State",
    "Unavailable",
    "automation_blueprints",
    "bind_memory",
    "catalog_entry",
    "create_with_memory",
    "delegation_rows",
    "disable",
    "enable",
    "has_any",
    "install",
    "left_core_hint",
    "left_out",
    "left_out_command",
    "mcp_servers",
    "memory_backends",
    "memory_sources",
    "notify_curator",
    "notify_session_end",
    "notify_memory_renamed",
    "open_delegation",
    "platform_specs",
    "plugin_commands",
    "plugin_pages",
    "plugin_table",
    "plugin_terminals",
    "plugin_toolsets",
    "prepare_at_start",
    "prepare_every_profile",
    "enable_defaults_at_start",
    "previous_api",
    "previous_api_notice",
    "profile_skill_dirs",
    "prompt_sections",
    "remove",
    "repair",
    "skill_dirs",
    "terminal_choices",
    "tool_specs",
    "unloaded",
    "update",
]


def __getattr__(name: str) -> Any:
    if name not in _WHERE:
        raise AttributeError(f"module 'hermes.plugins' has no attribute {name!r}")
    value = getattr(importlib.import_module(f"hermes.plugins.{_WHERE[name]}"), name)
    globals()[name] = value
    return value


if TYPE_CHECKING:
    from hermes.plugins.bindings.blueprints import automation_blueprints
    from hermes.plugins.bindings.delegation import delegation_rows, open_delegation
    from hermes.plugins.bindings.gateway import platform_specs
    from hermes.plugins.bindings.hooks import notify_curator, notify_session_end
    from hermes.plugins.bindings.memory import (
        MemoryBackend,
        MemoryBinding,
        MemoryState,
        bind_memory,
        memory_backends,
        memory_sources,
    )
    from hermes.plugins.bindings.pages import plugin_pages
    from hermes.plugins.bindings.profile_memory import create_with_memory, notify_memory_renamed
    from hermes.plugins.bindings.prompt import prompt_sections
    from hermes.plugins.bindings.skills import profile_skill_dirs, skill_dirs
    from hermes.plugins.bindings.slash import plugin_commands
    from hermes.plugins.bindings.terminal import BoundTerminal, plugin_terminals, terminal_choices
    from hermes.plugins.bindings.tools import plugin_table, plugin_toolsets, tool_specs
    from hermes.plugins.installation.catalog import CatalogEntry, catalog_entry
    from hermes.plugins.installation.defaults import enable_defaults_at_start
    from hermes.plugins.installation.fetch import FetchError, Source
    from hermes.plugins.installation.ops import PluginOpError, disable, enable, install, remove, repair, update
    from hermes.plugins.installation.prepared import prepare_at_start, prepare_every_profile
    from hermes.plugins.installation.records import CatalogPin, Record
    from hermes.plugins.runtime.call import Failed
    from hermes.plugins.runtime.discover import (
        Origin,
        has_any,
        left_core_hint,
        previous_api,
        previous_api_notice,
        unloaded,
    )
    from hermes.plugins.runtime.host import Entry, Lists, Plugins, State
    from hermes.plugins.runtime.load import Phase, Unavailable
    from hermes.plugins.scope import left_out, left_out_command

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["commands", "management", "providers", "signin"]
