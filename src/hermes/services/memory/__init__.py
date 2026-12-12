"""`hermes memory`: built-in memory (`memories/MEMORY.md`, `USER.md`) and the choice of an external provider.

- `settings`: `MemorySettings` (the `memory` config section, parsed once), `ProviderName`.
- `providers`: provider plugins installed for the profile (`ProviderPlugin`), found without importing them.
- `verbs`: `status`, `setup`, `off`, `reset` (`Target`) with `main`'s screens.

The command-line side (effective config, toolsets, the home as shown) is `hermes.cli.commands.memory`.
The plugin host probes only the selected backend. Earlier packages remain visible for migration.
"""

from hermes.services.memory.providers import ProviderPlugin, State, backends, installed
from hermes.services.memory.settings import MemorySettings, ProviderName
from hermes.services.memory.verbs import Target, off, reset, setup, status

__all__ = ["MemorySettings", "ProviderName", "ProviderPlugin", "State", "Target", "backends",
           "installed", "off", "reset", "setup", "status"]
