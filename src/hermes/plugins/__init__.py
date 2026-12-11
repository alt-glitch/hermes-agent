"""The plugin host: finds a profile's plugins, keeps their on/off state, installs and removes them, and
turns what they declare into rows of Hermes' own registries. Plugins are written against `hermes_plugin`
(the SDK, `sdk/python`); nothing here is imported by a plugin.

- `_discover`: plugin directories and their manifests, read without importing anything.
- `_records`: `plugins/.install-metadata.json`, the installer's provenance rows (`main`'s format).
- `_host`: `Plugins` (one profile's plugins in this process), `Entry`, `State`, `Lists`.
- `_load`: `Activation`, importing one plugin under `hermes_plugins.*` the first time it is needed.
- `_handle`: `PluginHandle`, the `hermes_plugin.Plugin` a plugin's code is handed.
- `_call`: the one boundary every call into plugin code goes through (deadline, every exception).
- `_sessions`: read-only session facts for plugins.
- `_fetch`, `_catalog`, `_ops`: sources, the catalog, and the install/update/remove/enable/disable
  transactions with `repair`.
"""

from hermes.plugins._call import Failed
from hermes.plugins._catalog import CatalogEntry
from hermes.plugins._discover import Origin, has_any
from hermes.plugins._fetch import FetchError, Source
from hermes.plugins._host import Entry, Lists, Plugins, State
from hermes.plugins._load import Phase, Unavailable
from hermes.plugins._ops import PluginOpError, disable, enable, install, remove, repair, update
from hermes.plugins._records import CatalogPin, Record

__all__ = [
    "CatalogEntry", "CatalogPin", "Entry", "Failed", "FetchError", "Lists", "Origin", "Phase", "PluginOpError",
    "Plugins", "Record", "Source", "State", "Unavailable", "disable", "enable", "has_any", "install", "remove",
    "repair", "update",
]
