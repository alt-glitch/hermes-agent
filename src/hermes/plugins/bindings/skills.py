"""Read-only skill directories contributed by enabled manifests, without activating plugin code."""

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.plugins.runtime.host import Plugins

type SkillDirs = tuple[tuple[str, Path], ...]


def skill_dirs(plugins: Plugins | None) -> SkillDirs:
    if plugins is None:
        return ()
    roots = []
    for entry in plugins.enabled:
        if not entry.manifest or not entry.manifest.skills:
            continue
        try:
            root = (entry.path / entry.manifest.skills).resolve(strict=True)
            if root.is_dir() and root.is_relative_to(entry.path.resolve()):
                roots.append((entry.id, root))
        except (OSError, RuntimeError):
            continue
    return tuple(roots)


def profile_skill_dirs(home: Home, config: Config, environ: Mapping[str, str], cwd: Path | None) -> SkillDirs:
    """Catalog readers outside an agent session have no live registry. Use the same activation rules."""
    if not config.get("plugins.enabled"):
        return ()
    from hermes.plugins.runtime.host import Plugins

    return skill_dirs(Plugins.open(home, environ, cwd=cwd))
