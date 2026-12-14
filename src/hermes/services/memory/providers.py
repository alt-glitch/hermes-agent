"""Memory provider plugins installed for a profile, found by reading their files (never importing them).

`main` offers as a provider any plugin package under `<home>/plugins/` (and the project's
`.hermes/plugins/` when `HERMES_ENABLE_PROJECT_PLUGINS` is on) whose modules name its provider contract.
Only a manifest and explicit enablement can authorize code. Old packages are listed for migration.
"""

from pathlib import Path

from hermes.plugins import MemoryBackend as ProviderPlugin
from hermes.plugins import MemoryState as State
from hermes.plugins import memory_backends as backends

__all__ = ["ProviderPlugin", "State", "backends", "installed"]


def installed(roots: list[Path]) -> list[ProviderPlugin]:
    """Provider plugins in *roots*, by name, each root in order."""
    found: list[ProviderPlugin] = []
    for root in roots:
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        found += [
            ProviderPlugin(c.name, c)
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
