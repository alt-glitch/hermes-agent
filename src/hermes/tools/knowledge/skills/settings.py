"""The `skills:` config and the host facts every skills surface reads, parsed once into
`SkillSettings`, plus the offer-time gates and the index description clip.

Offer-time gates (host OS, runtime environment, required apps) hide a skill from listings; an
explicit load still checks only the host OS.
"""

import ast
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core import paths
from hermes.core.platform import container_in
from hermes.core.scalars import parse_bool
from hermes.tools.knowledge.skills import project
from hermes.tools.toolsets.platforms import profile_uses_kanban

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.home import Home

# Never disableable: the system prompt points at `hermes-agent` unconditionally.
ESSENTIAL_SKILLS = frozenset({"hermes-agent"})
PLATFORM_MAP = {"macos": "darwin", "linux": "linux", "windows": "win32"}
DESC_LIMIT, DESC_LIMIT_MAX = 60, 1024
_LAST_WHITESPACE = re.compile(r"\s\S*$")
_CLIP_TRAIL = re.compile("[\\s.,;:\\-\u2013\u2014(/]+$")


def string_list(value: Any) -> list[str]:
    """A config list that `hermes config set` may have stored as a JSON/Python-literal string."""
    if isinstance(value, str):
        if value.strip().startswith("["):
            try:
                parsed = ast.literal_eval(value.strip())
            except (ValueError, SyntaxError):
                parsed = None
            if isinstance(parsed, list):
                return [str(item) for item in parsed]
        return [value]
    return [str(item) for item in value] if isinstance(value, (list, tuple, set, frozenset)) else []


def _name_set(value: Any) -> frozenset[str]:
    return frozenset(n.strip() for n in string_list(value) if n.strip())


def _path_entries(raw: Any) -> list[str]:
    raw = [raw] if isinstance(raw, str) else raw
    return [e for e in (str(x).strip() for x in raw) if e] if isinstance(raw, list) else []


def _desc_limit(value: Any) -> int:
    """`skills.index_desc_limit` clamped to 60..1024; 60 when unset or not an integer."""
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            return DESC_LIMIT
    if not isinstance(value, int) or isinstance(value, bool):
        return DESC_LIMIT
    return max(DESC_LIMIT, min(value, DESC_LIMIT_MAX))


def _environments(config: Config, environ: Mapping[str, str]) -> frozenset[str]:
    """Runtime environments that are active. Unknown tags are treated as active by the gate."""
    active = set()
    if environ.get("HERMES_KANBAN_TASK") or environ.get("HERMES_KANBAN_BOARD") or profile_uses_kanban(config.data):
        active.add("kanban")
    if container_in(environ):
        active.add("docker")
    if os.path.isdir("/run/s6") or os.path.isdir("/package/admin/s6-overlay"):
        active.add("s6")
    return frozenset(active)


@dataclass(frozen=True, slots=True)
class SkillSettings:
    home: Path                              # the profile home as spelled
    local: Path                             # <home>/skills
    create_dir: Path | None                 # skills.create_dir when it differs from local
    external_dirs: tuple[Path, ...]         # existing, deduplicated, never local
    disabled: frozenset[str]                # skills.disabled
    platform_disabled: Mapping[str, frozenset[str]]
    desc_limit: int
    template_vars: bool
    inline_shell: bool
    inline_shell_timeout: int
    os_platform: str                        # sys.platform of the host the skills run on
    environments: frozenset[str]            # detected `environments:` tags
    environ: Mapping[str, str]
    project_dirs: tuple[Path, ...] = ()   # trusted roots in this conversation
    plugin_dirs: tuple[tuple[str, Path], ...] = ()  # plugin id and read-only root

    @classmethod
    def parse(cls, home: Home, config: Config, environ: Mapping[str, str], *, cwd: Path | None = None,
              plugin_dirs: tuple[tuple[str, Path], ...] = ()) -> SkillSettings:
        root = Path(home.path)
        local = root / "skills"
        cfg = config.get("skills")
        cfg = cfg if isinstance(cfg, dict) else {}
        pd = cfg.get("platform_disabled")
        trusted = _path_entries(cfg.get("trusted_project_dirs")) if cfg.get("project_discovery") is not False else []
        return cls(
            project_dirs=project.roots(cwd, trusted, local, environ),
            plugin_dirs=plugin_dirs,
            home=root, local=local, create_dir=_create_dir(cfg.get("create_dir"), root, local, environ),
            external_dirs=_external_dirs(cfg.get("external_dirs"), root, local, environ),
            disabled=_name_set(cfg.get("disabled")),
            platform_disabled={str(k): _name_set(v) for k, v in pd.items()} if isinstance(pd, dict) else {},
            desc_limit=_desc_limit(cfg.get("index_desc_limit")),
            template_vars=bool(cfg.get("template_vars", True)), inline_shell=parse_bool(cfg.get("inline_shell")),
            inline_shell_timeout=int(cfg.get("inline_shell_timeout", 10) or 10),
            os_platform=sys.platform, environments=_environments(config, environ), environ=environ)

    def disabled_for(self, platform: str | None) -> frozenset[str]:
        """Global list plus the platform's list, minus the essential skills."""
        extra = self.platform_disabled.get(platform, frozenset()) if platform else frozenset()
        return (self.disabled | extra) - ESSENTIAL_SKILLS

    def platform_ok(self, platforms: tuple[str, ...] | list[str]) -> bool:
        if not platforms:
            return True
        for platform in platforms:
            normalized = str(platform).lower().strip()
            if self.os_platform.startswith(PLATFORM_MAP.get(normalized, normalized)):
                return True
        return False

    def environment_ok(self, environments: tuple[str, ...]) -> bool:
        tags = [e.lower().strip() for e in environments]
        known = {"kanban", "docker", "s6"}
        return not tags or any(t in self.environments or t not in known for t in tags if t)

    def offerable(self, platforms: tuple[str, ...], environments: tuple[str, ...],
                  requires_apps: tuple[str, ...]) -> bool:
        """The offer-time gates. ``requires_apps`` names resolve through an app-declaration registry
        this build does not have, and an unresolvable name hides the skill."""
        return self.platform_ok(platforms) and self.environment_ok(environments) and not requires_apps


def expand(entry: str, home: Path, environ: Mapping[str, str]) -> Path:
    """`~` and `${VAR}` from *environ*; a relative entry is anchored at the home."""
    p = Path(paths.expand_user(paths.expand_vars(entry, environ), environ))
    return p if p.is_absolute() else home / p


def _external_dirs(raw: Any, home: Path, local: Path, environ: Mapping[str, str]) -> tuple[Path, ...]:
    local_real, found = local.resolve(), []
    for entry in _path_entries(raw):
        p = expand(entry, home, environ).resolve()
        if p != local_real and p not in found and p.is_dir():
            found.append(p)
    return tuple(found)


def _create_dir(raw: Any, home: Path, local: Path, environ: Mapping[str, str]) -> Path | None:
    entry = str(raw).strip() if raw and isinstance(raw, (str, os.PathLike)) else ""
    if not entry:
        return None
    try:
        resolved = expand(entry, home, environ).resolve()
        return None if resolved == local.resolve() else resolved
    except OSError:
        return expand(entry, home, environ)


def clip_description(desc: str, limit: int) -> str:
    """*desc* fitted to *limit*, cut at a word boundary so the index never shows a half word."""
    if len(desc) <= limit:
        return desc
    head = desc[:limit - 2]  # one char past the budget: whitespace there means the last word is whole
    boundary = _LAST_WHITESPACE.search(head)
    if not boundary or boundary.start() == 0:
        return desc[:limit - 3] + "..."
    return _CLIP_TRAIL.sub("", head[:boundary.start()]) + "..."
