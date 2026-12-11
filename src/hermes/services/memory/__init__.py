"""`hermes memory`: built-in memory (`memories/MEMORY.md`, `USER.md`) and the choice of an external provider.

- `settings`: `MemorySettings` (the `memory` config section, parsed once), `ProviderName`.
- `providers`: provider plugins installed for the profile (`ProviderPlugin`), found without importing them.
- `verbs`: `status`, `setup`, `off`, `reset` (`Target`) with `main`'s screens.

The command-line side (effective config, toolsets, the home as shown) is `hermes.cli.commands.memory`.
This build loads no memory provider plugin (the plugin host has no memory backend yet): `setup` reports
what is installed and changes nothing; `off` and `reset` are whole.
"""

from hermes.services.memory.providers import ProviderPlugin, installed
from hermes.services.memory.settings import MemorySettings, ProviderName
from hermes.services.memory.verbs import Target, off, reset, setup, status

__all__ = ["MemorySettings", "ProviderName", "ProviderPlugin", "Target", "installed", "off", "reset", "setup", "status"]
