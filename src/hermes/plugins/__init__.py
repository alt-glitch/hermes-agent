"""The plugin host: finds a profile's plugins, keeps their on/off state, installs and removes them, and
turns what they declare into rows of Hermes' own registries. Plugins are written against `hermes_plugin`
(the SDK, `sdk/python`); nothing here is imported by a plugin.

- `_discover`: plugin directories and their manifests, read without importing anything; `unloaded`, the
  note for an id that names a plugin written for the previous API.
- `_records`: `plugins/.install-metadata.json`, the installer's provenance rows (`main`'s format).
- `_host`: `Plugins` (one profile's plugins in this process), `Entry`, `State`, `Lists`.
- `_load`: `Activation`, importing one plugin under `hermes_plugins.*` the first time it is needed.
- `_handle`: `PluginHandle`, the `hermes_plugin.Plugin` a plugin's code is handed.
- `_call`: the one boundary every call into plugin code goes through (deadline, every exception).
- `_sessions`: read-only session facts for plugins.
- `_bind_tools`: plugin tools as `ToolSpec` rows (`tool_specs`).
- `providers`: plugin model providers as rows of the model layer's table (`catalog`), and their transports.
- `_fetch`, `_catalog`, `_ops`: sources, the catalog, and the install/update/remove/enable/disable
  transactions with `repair`.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

# Names load on first use: a process asks `has_any(home)` first, and a profile with no plugins never imports
# the rest of the host (or the SDK).
_WHERE = {
    "tool_specs": "_bind_tools", "plugin_toolsets": "_bind_tools", "prompt_sections": "_bind_prompt",
    "Failed": "_call", "CatalogEntry": "_catalog", "catalog_entry": "_catalog", "Origin": "_discover",
    "has_any": "_discover", "unloaded": "_discover", "previous_api": "_discover",
    "previous_api_notice": "_discover", "FetchError": "_fetch", "Source": "_fetch", "Entry": "_host",
    "Lists": "_host",
    "Plugins": "_host", "State": "_host", "Phase": "_load", "Unavailable": "_load", "PluginOpError": "_ops",
    "disable": "_ops", "enable": "_ops", "install": "_ops", "remove": "_ops", "repair": "_ops", "update": "_ops",
    "CatalogPin": "_records", "Record": "_records",
}

__all__ = [
    "CatalogEntry",
    "CatalogPin",
    "Entry",
    "Failed",
    "FetchError",
    "Lists",
    "Origin",
    "Phase",
    "PluginOpError",
    "Plugins",
    "Record",
    "Source",
    "State",
    "Unavailable",
    "catalog_entry",
    "disable",
    "enable",
    "has_any",
    "install",
    "plugin_toolsets",
    "previous_api",
    "previous_api_notice",
    "prompt_sections",
    "remove",
    "repair",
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
    from hermes.plugins._bind_prompt import prompt_sections
    from hermes.plugins._bind_tools import plugin_toolsets, tool_specs
    from hermes.plugins._call import Failed
    from hermes.plugins._catalog import CatalogEntry, catalog_entry
    from hermes.plugins._discover import Origin, has_any, previous_api, previous_api_notice, unloaded
    from hermes.plugins._fetch import FetchError, Source
    from hermes.plugins._host import Entry, Lists, Plugins, State
    from hermes.plugins._load import Phase, Unavailable
    from hermes.plugins._ops import PluginOpError, disable, enable, install, remove, repair, update
    from hermes.plugins._records import CatalogPin, Record
