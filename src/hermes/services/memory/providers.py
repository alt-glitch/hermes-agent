"""Memory provider plugins installed for a profile, found by reading their files (never importing them).

`main` offers as a provider any plugin package under `<home>/plugins/` (and the project's
`.hermes/plugins/` when `HERMES_ENABLE_PROJECT_PLUGINS` is on) whose modules name its provider contract.
Only a manifest and explicit enablement can authorize code. Old packages are listed for migration.
"""

import enum
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.core.profiles.ownership import marker
from hermes.plugins import Plugins, bind_memory, memory_sources
from hermes.services.memory.settings import ProviderName


class State(enum.Enum):
    LEGACY = "not loaded by this build"
    INACTIVE = "not selected"
    DISABLED = "disabled"
    REMOTE = "runs elsewhere"
    FAILED = "could not load"
    AVAILABLE = "available"
    UNAVAILABLE = "not available"


@dataclass(frozen=True, slots=True)
class ProviderPlugin:
    name: ProviderName
    folder: Path
    state: State = State.LEGACY
    hint: str = ""


def backends(home: Home, environ: Mapping[str, str], cwd: Path, config: Config, selected: str) -> list[ProviderPlugin]:
    """Inspect manifests. Only the selected backend is initialized, then closed before returning."""
    found: list[ProviderPlugin] = []
    with closing(Plugins.open(home, environ, cwd=cwd)) as plugins:
        sources = memory_sources(plugins)
        for source in sources:
            entry, backend = source.plugin, source.backend
            name = ProviderName(backend.name)
            hint = "no setup needed"
            if entry.manifest:
                if entry.manifest.secrets:
                    hint = "requires API key"
                elif entry.manifest.settings:
                    hint = "local"
            if not entry.usable:
                state = State.DISABLED
                hint = f"enable with hermes plugins enable {entry.id}"
            elif marker(home):
                state = State.REMOTE
            elif name != selected:
                state = State.INACTIVE
            else:
                own = config.get(("memory", name))
                binding = bind_memory(plugins, name, own if isinstance(own, dict) else {}, probe=True)
                if binding is None:
                    state = State.FAILED
                else:
                    with closing(binding):
                        state = State.AVAILABLE if binding.available() else State.UNAVAILABLE
            found.append(ProviderPlugin(name, entry.path, state, hint))
    return found


def installed(roots: list[Path]) -> list[ProviderPlugin]:
    """Provider plugins in *roots*, by name, each root in order."""
    found: list[ProviderPlugin] = []
    for root in roots:
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        found += [
            ProviderPlugin(ProviderName(c.name), c)
            for c in children
            if c.is_dir() and not (c / "plugin.toml").exists() and not c.name.startswith(("_", ".")) and _is_provider(c)
        ]
    return found


def _is_provider(folder: Path) -> bool:
    """A package whose modules name the provider contract (main reads the same words, then parses to
    be sure; a report needs no more certainty than the words)."""
    if not (folder / "__init__.py").is_file():
        return False
    for module in sorted(folder.glob("*.py")):
        try:
            text = module.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if "register_memory_provider" in text or "MemoryProvider" in text:
            return True
    return False
