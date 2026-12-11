"""Memory provider plugins installed for a profile, found by reading their files (never importing them).

`main` offers as a provider any plugin package under `<home>/plugins/` (and the project's
`.hermes/plugins/` when `HERMES_ENABLE_PROJECT_PLUGINS` is on) whose modules name its provider contract.
This build's plugin host has no memory backend yet, so every one found is reported, not loaded.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from hermes.services.memory.settings import ProviderName


@dataclass(frozen=True, slots=True)
class ProviderPlugin:
    name: ProviderName
    folder: Path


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
            if c.is_dir() and not c.name.startswith(("_", ".")) and _is_provider(c)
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
