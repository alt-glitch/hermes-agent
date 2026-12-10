"""Lightweight skill metadata utilities shared by prompt_builder and skills_tool.
Import-light by design: no tool registry or provider resolution at import time; the config
readers import hermes_cli's config modules on first use."""

import ast
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Any, Callable, Optional

from hermes_constants import (
    get_skills_dir,
    get_subprocess_home,
)

logger = logging.getLogger(__name__)

PLATFORM_MAP = {"macos": "darwin", "linux": "linux", "windows": "win32"}

# Where profile-distribution installs stage and set aside a dir they swap in (same parent, so the
# rename stays atomic); a backup a lock keeps there must never be discovered as a second copy.
DIST_SWAP_DIR = ".hermes-dist"

EXCLUDED_SKILL_DIRS = frozenset((
    ".git", ".github", ".hub", ".archive", ".curator_backups", ".locks", DIST_SWAP_DIR,
    ".venv", "venv", "node_modules", "site-packages", "__pycache__",
    ".tox", ".nox", ".pytest_cache", ".mypy_cache", ".ruff_cache",
))

# Progressive-disclosure support dirs inside a skill package: loaded explicitly
# via skill_view(skill, file_path=...), never scanned as standalone skills.
SKILL_SUPPORT_DIRS = frozenset(("references", "templates", "assets", "scripts"))

def is_excluded_skill_path(path, *, root: Optional[Path] = None) -> bool:
    """True if *path* should be skipped by skill scanners (VCS/dependency/cache
    dirs + support packages). Apply to every SKILL.md from a direct ``rglob``."""
    parts = PurePath(str(path)).parts
    return any(part in EXCLUDED_SKILL_DIRS for part in parts) or is_skill_support_path(path, root=root)


def is_skill_support_path(path, *, root: Optional[Path] = None) -> bool:
    """True if *path* is under a support dir sitting directly inside a skill root
    (``skills/scripts/foo`` stays discoverable: no ``SKILL.md`` above ``scripts``)."""
    path_obj = path if isinstance(path, Path) else Path(str(path))
    parts = path_obj.parts
    base = root if root is not None and not path_obj.is_absolute() else Path()
    # Only components before the leaf can be containing support directories.
    return any(
        part in SKILL_SUPPORT_DIRS and (base / Path(*parts[:idx]) / "SKILL.md").exists()
        for idx, part in enumerate(parts[:-1])
        if idx > 0
    )


@dataclass(frozen=True, slots=True)
class ManifestError:
    """Why a SKILL.md was rejected. Every consumer treats a rejected file the same way: it is not a skill."""
    reason: str

    def __str__(self) -> str:
        return self.reason


def _is_fence(line: str) -> bool:
    return line.rstrip(" \t") == "---"


def _scalar_text(frontmatter: dict[str, Any], key: str) -> str | None | ManifestError:
    """A frontmatter field that must be text: numbers read as their text, absent or null as None."""
    value = frontmatter.get(key)
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ManifestError(f"'{key}' must be a string, not {type(value).__name__}")


@dataclass(frozen=True, slots=True)
class SkillManifest:
    """A parsed SKILL.md: the one reader of its frontmatter.

    The file opens with a line ``---``, then YAML (the shared ``hermes_yaml`` policy, so duplicate
    keys are an error), then a line ``---``; a UTF-8 BOM and CRLF line ends are accepted. A file that
    does not open with ``---`` has no frontmatter and is all body. Everything else that goes wrong is a
    :class:`ManifestError`: an unclosed block, malformed YAML, a block that is not a mapping, or a
    ``name``/``description`` that is a list or mapping. ``frontmatter`` must not be mutated.
    """
    frontmatter: dict[str, Any]
    body: str
    name: str | None            # declared name; None when absent or blank (callers fall back to the dir name)
    description: str            # "" when absent
    platforms: tuple[str, ...]  # raw ``platforms:`` values; () means every OS
    metadata: dict[str, Any]    # ``metadata:`` when it is a mapping, else {}

    @classmethod
    def parse(cls, data: bytes | str) -> "SkillManifest | ManifestError":
        text = data.decode("utf-8-sig", errors="replace") if isinstance(data, bytes) else data.removeprefix("\ufeff")
        lines = text.replace("\r\n", "\n").split("\n")
        if not _is_fence(lines[0]):
            return cls({}, text, None, "", (), {})
        end = next((i for i in range(1, len(lines)) if _is_fence(lines[i])), None)
        if end is None:
            return ManifestError("frontmatter is not closed: no '---' line after the opening one")
        from hermes_yaml import safe_load
        try:
            frontmatter = safe_load("\n".join(lines[1:end]))
        except Exception as e:  # ruamel raises parser, scanner and constructor errors of several types
            return ManifestError(f"invalid YAML frontmatter: {e}")
        if frontmatter is None:
            frontmatter = {}
        if not isinstance(frontmatter, dict):
            return ManifestError("frontmatter must be a YAML mapping")
        name, description = _scalar_text(frontmatter, "name"), _scalar_text(frontmatter, "description")
        for value in (name, description):
            if isinstance(value, ManifestError):
                return value
        platforms = frontmatter.get("platforms") or ()
        metadata = frontmatter.get("metadata")
        return cls(
            frontmatter=frontmatter, body="\n".join(lines[end + 1:]),
            name=name if name and name.strip() else None, description=description or "",
            platforms=tuple(map(str, platforms)) if isinstance(platforms, (list, tuple)) else (str(platforms),),
            metadata=metadata if isinstance(metadata, dict) else {})

    @classmethod
    def read(cls, path: Path) -> "SkillManifest | ManifestError":
        try:
            return cls.parse(Path(path).read_bytes())
        except OSError as e:
            return ManifestError(f"cannot read {path}: {e.strerror or e}")

    @property
    def hermes(self) -> dict[str, Any]:
        """``metadata.hermes``, or {} when absent or not a mapping."""
        hermes = self.metadata.get("hermes")
        return hermes if isinstance(hermes, dict) else {}

    def body_summary(self) -> str:
        """First non-heading body line: what list surfaces show for a skill without a description."""
        return next((ln for ln in map(str.strip, self.body.strip().split("\n")) if ln and not ln.startswith("#")), "")


def skill_name_of(skill_md: Path, fallback: str) -> str:
    """The declared name of a SKILL.md, else *fallback* (unreadable, rejected or nameless)."""
    manifest = SkillManifest.read(skill_md)
    return manifest.name if isinstance(manifest, SkillManifest) and manifest.name else fallback


def parse_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    """``(frontmatter, body)`` of a SKILL.md text through :class:`SkillManifest`; a rejected file reads as
    ``({}, content)``. Kept for callers outside the skills subsystem."""
    manifest = SkillManifest.parse(content)
    return (manifest.frontmatter, manifest.body) if isinstance(manifest, SkillManifest) else ({}, content)


def skill_matches_platform_list(platforms: Any) -> bool:
    """Return True when *platforms* is compatible with the current OS."""
    if not platforms:
        return True
    if not isinstance(platforms, (list, tuple)):
        platforms = [platforms]
    current = sys.platform
    for platform in platforms:
        normalized = str(platform).lower().strip()
        mapped = PLATFORM_MAP.get(normalized, normalized)
        if current.startswith(mapped):
            return True
    return False


# An ``environments:`` tag is a *relevance* gate for offer surfaces (index,
# autocomplete, slash commands), not a compatibility gate: an explicit load
# (skill_view, --skills) always succeeds. Detection is cached per process.

_ENV_DETECT_CACHE: dict[str, bool] = {}


def _detect_kanban() -> bool:
    # Mirror tools/kanban_tools.py: a dispatcher-spawned worker (env vars, but
    # only when this execution OWNS the task — delegate children / in-process
    # cron see the worker's vars) or a profile opted into the kanban toolset.
    if os.getenv("HERMES_KANBAN_TASK") or os.getenv("HERMES_KANBAN_BOARD"):
        try:
            from agent.delegation_context import is_dispatcher_owned_worker_context
            owned = is_dispatcher_owned_worker_context()
        except Exception:
            owned = True
        if owned:
            return True
    try:
        from tools.kanban_tools import _profile_has_kanban_toolset
        return bool(_profile_has_kanban_toolset())
    except Exception:
        return False


def _detect_docker() -> bool:
    try:
        from hermes_constants import is_container
        return is_container()
    except Exception:
        return False


_ENV_DETECTORS: dict[str, Callable[[], bool]] = {
    "kanban": _detect_kanban, "docker": _detect_docker,
    "s6": lambda: os.path.isdir("/run/s6") or os.path.isdir("/package/admin/s6-overlay"),  # s6-overlay is PID 1 in the image
}


def _detect_environment(env: str) -> bool:
    """True when the named runtime environment is active (unknown => True).
    Cached per process EXCEPT ``kanban``: that verdict is context-dependent
    (delegate children / in-process cron see the worker's vars), so a
    process-wide cache would leak the first asker's answer to the others."""
    if env != "kanban" and env in _ENV_DETECT_CACHE:
        return _ENV_DETECT_CACHE[env]
    detector = _ENV_DETECTORS.get(env)
    result = detector() if detector else True
    _ENV_DETECT_CACHE[env] = result
    return result


def skill_matches_environment_list(environments) -> bool:
    """True when ANY declared ``environments:`` tag is active (none = all; unknown tags fail open).
    Offer-time filter only."""
    tags = [str(env).lower().strip() for env in environments or ()]
    return not tags or any(_detect_environment(tag) for tag in tags if tag)


def skill_matches_apps_list(names) -> bool:
    """True when every app named in ``requires_apps:`` has a registered declaration this host satisfies.

    Names resolve through ``hermes_platform.declaration`` (registered by whoever owns the server,
    e.g. the plugin loader); the check is the same ``availability()`` the MCP check_fn uses. An
    unknown name hides the skill (fail closed). Offer-time filter, like ``environments:``.
    """
    if not names:
        return True
    from hermes_platform import declaration
    from hermes_platform.resolver.availability import availability

    for name in names:
        decl = declaration.lookup(str(name).strip())
        if decl is None or decl.app is None or not availability(decl).offerable:
            return False
    return True


def skill_offerable(frontmatter: dict[str, Any]) -> bool:
    """The offer-time gates (host OS, runtime environment, required apps) over a parsed frontmatter."""
    def listed(key):
        value = frontmatter.get(key)
        return value if isinstance(value, list) else [value] if value else []
    return (skill_matches_platform_list(listed("platforms")) and skill_matches_environment_list(listed("environments"))
            and skill_matches_apps_list(listed("requires_apps")))


def _load_skill_config() -> dict[str, Any]:
    """The active profile's config.yaml as written, from the shared raw-read cache. While the file
    is unparsable it is the last good parse, so ``skills.disabled`` and the trust lists stay in
    force (#148812). Raw on purpose: skill paths expand ``~``/``${HOME}`` against the tool HOME
    (#12260), which the expanding loaders would already have resolved. Never mutate the result."""
    from hermes_cli.config_effective import load_user_config_raw_last_good
    return load_user_config_raw_last_good()


def _skills_cfg() -> Optional[dict[str, Any]]:
    """The ``skills:`` mapping from config.yaml, or None when absent/malformed."""
    skills_cfg = _load_skill_config().get("skills")
    return skills_cfg if isinstance(skills_cfg, dict) else None


def _skills_cfg_get(key: str) -> Any:
    """``skills.<key>`` from config.yaml, or None when the section is absent/malformed."""
    skills_cfg = _skills_cfg()
    return skills_cfg.get(key) if skills_cfg is not None else None


def _expand_path(entry: str) -> Path:
    """Expand ``~`` and ``${VAR}`` in a config path entry."""
    return Path(os.path.expanduser(os.path.expandvars(entry)))


def _home_relative(p: Path) -> Path:
    """Anchor a relative config path at HERMES_HOME; absolute paths pass through."""
    from hermes_constants import get_hermes_home
    return p if p.is_absolute() else get_hermes_home() / p


# Never disableable: `hermes-agent` is the agent's own operating manual and the
# system prompt points at it unconditionally.
ESSENTIAL_SKILLS: frozenset = frozenset({"hermes-agent"})


def get_disabled_skill_names(platform: str | None = None) -> set[str]:
    """Disabled skill names from config.yaml: global list ∪ platform list
    (*platform* defaults to ``HERMES_PLATFORM`` / ``HERMES_SESSION_PLATFORM``)."""
    skills_cfg = _skills_cfg()
    if skills_cfg is None:
        return set()
    from gateway.session_context import get_session_env
    resolved_platform = platform or os.getenv("HERMES_PLATFORM") or get_session_env("HERMES_SESSION_PLATFORM")
    disabled = _normalize_string_set(skills_cfg.get("disabled"))
    platform_disabled = (skills_cfg.get("platform_disabled") or {}).get(resolved_platform) if resolved_platform else None
    if platform_disabled is not None:
        disabled |= _normalize_string_set(platform_disabled)
    return disabled - ESSENTIAL_SKILLS


def parse_config_string_list(value) -> list[str]:
    """Normalize a config value that may hold a JSON-array string into a list.
    ``hermes config set`` stores lists as quoted JSON/Python-literal strings;
    treating one as a single name would silently filter nothing. A scalar
    string still means one name.

    See #13026, #86661.
    """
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


def _normalize_string_set(values) -> set[str]:
    return {name.strip() for name in parse_config_string_list(values) if name.strip()}


def _config_str_list(raw) -> list[str]:
    """A scalar-or-list config entry as a list of stripped non-empty strings."""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [e for e in (str(entry).strip() for entry in raw) if e]


def _external_dirs_cache_clear() -> None:
    """Nothing is cached any more. A ``hermes update`` from before the package manager still calls this
    after swapping the checkout under it (tests/compat/old_updater_surface.json)."""


def get_external_skills_dirs() -> list[Path]:
    """Validated, deduplicated ``skills.external_dirs`` (existing dirs only). Entries
    are ``~``/``${VAR}`` expanded, relative to HERMES_HOME; the local skills dir is skipped."""
    skills_cfg = _skills_cfg()
    if skills_cfg is None:
        return []
    local_skills = get_skills_dir().resolve()
    result: list[Path] = []
    for entry in _config_str_list(skills_cfg.get("external_dirs")):
        p = _home_relative(_expand_path(entry)).resolve()
        if p == local_skills or p in result:
            continue
        if p.is_dir():
            result.append(p)
        else:
            logger.debug("External skills dir does not exist, skipping: %s", p)
    return result


def get_skill_create_dir() -> Optional[Path]:
    """Configured ``skills.create_dir`` (need not exist yet), or None when unset;
    relative to HERMES_HOME; a value equal to the local skills dir counts as unset."""
    raw = _skills_cfg_get("create_dir")
    entry = str(raw).strip() if raw and isinstance(raw, (str, os.PathLike)) else ""
    if not entry:
        return None
    p = _home_relative(_expand_path(entry))
    try:
        resolved = p.resolve()
    except OSError:
        resolved = p
    try:
        if resolved == get_skills_dir().resolve():
            return None
    except OSError:
        pass
    return resolved


def display_skill_create_dir() -> str:
    """User-facing path where new skills are created (``~/`` shorthand when
    possible); tool schema descriptions and prompts follow ``skills.create_dir``."""
    from hermes_constants import display_hermes_home
    create_dir = get_skill_create_dir()
    if create_dir is None:
        return f"{display_hermes_home()}/skills/"
    if create_dir.is_relative_to(Path.home()):
        return "~/" + create_dir.relative_to(Path.home()).as_posix() + "/"
    return create_dir.as_posix() + "/"


# Cross-directory precedence, lowest tier wins: trusted project > local profile > skills.create_dir >
# skills.external_dirs (``agent.skill_catalog`` resolves names over them).
TIER_PROJECT, TIER_LOCAL, TIER_CREATE_DIR, TIER_EXTERNAL = range(4)
# Leading words of every same-tier refusal (skill_view error, preload/cron label) — one spelling.
AMBIGUOUS_SKILL_PREFIX = "Ambiguous skill name "


def get_skill_search_roots(local: Optional[Path] = None, *, include_project: bool = True) -> list[tuple[int, Path]]:
    """``(tier, dir)`` for every skill root in precedence order — the ONE ordering the skills list,
    prompt index, slash commands, skill_view, preload and cron share. *local* overrides the profile
    skills dir (skills_tool passes its live root); that entry is kept even when missing."""
    roots = [(TIER_PROJECT, d) for d in get_project_skills_dirs()] if include_project else []
    roots.append((TIER_LOCAL, Path(local) if local is not None else get_skills_dir()))
    create_dir = get_skill_create_dir()
    if create_dir is not None and create_dir.is_dir():
        roots.append((TIER_CREATE_DIR, create_dir))
    roots += [(TIER_EXTERNAL, d) for d in get_external_skills_dirs()]
    seen: set[Path] = set()
    return [(t, d) for t, d in roots if not (d in seen or seen.add(d))]


def get_all_skills_dirs() -> list[Path]:
    """Skill dirs: local ``~/.hermes/skills/`` first, then create_dir, then external.
    Trusted project dirs are NOT included (higher precedence; see get_project_skills_dirs)."""
    return [d for _tier, d in get_skill_search_roots(include_project=False)]


# Project-local skills (<root>/.hermes/skills, <root>/.agents/skills; root = nearest
# .git ancestor) are a prompt-injection vector if auto-sourced from any clone, so
# they load only when the root is in ``skills.trusted_project_dirs``; then they
# override same-named profile/bundled skills. cwd + trust list are session-fixed
# so the skills index stays byte-stable.

PROJECT_SKILLS_SUBDIRS = (os.path.join(".hermes", "skills"), os.path.join(".agents", "skills"))

_PROJECT_ROOT_MAX_DEPTH = 64  # walk-up bound for pathological cwds


def find_project_root(start: Optional[Path] = None) -> Optional[Path]:
    """Nearest ancestor containing ``.git`` (dir or worktree file), or None.
    Without *start*, the surface's effective working directory wins over the process cwd — the same
    ladder every other cwd consumer reads (``resolve_agent_cwd``: session-bound cwd, then the scope's
    ``TERMINAL_CWD``, then the process cwd). The session cwd comes first because a multi-session host
    (TUI/desktop gateway) pins each session's workspace there while its terminal scope resolves a
    placeholder ``terminal.cwd`` to ``$HOME``; reading only the scope made every project skill invisible
    on those surfaces (#114359). ``TERMINAL_CWD`` is the per-surface workdir the terminal tool and cron
    jobs use (a cron job sets it from its per-job ``workdir`` without chdir'ing the scheduler process),
    which lets non-interactive surfaces inherit a prior interactive trust decision by project identity —
    and a surface with no workdir in a trusted repo simply resolves no project and loads nothing (#48975).
    """
    try:
        if start is None:
            from agent.runtime_cwd import resolve_agent_cwd
            start = resolve_agent_cwd()
        cur = Path(start).resolve()
    except OSError:
        return None
    home = Path.home().resolve()
    try:
        for _ in range(_PROJECT_ROOT_MAX_DEPTH):
            if (cur / ".git").exists():
                # A dotfiles checkout AT home would make every session
                # project-scoped; treat home itself as non-project.
                return None if cur == home else cur
            if cur.parent == cur:
                return None
            cur = cur.parent
    except OSError:
        pass
    return None


def _project_trusted_dirs_from_config() -> set[Path]:
    """Resolved set of trusted project roots from ``skills.trusted_project_dirs``."""
    result: set[Path] = set()
    for entry in _config_str_list(_skills_cfg_get("trusted_project_dirs")):
        try:
            result.add(_expand_path(entry).resolve())
        except OSError:
            continue
    return result


def is_project_root_trusted(root: Path) -> bool:
    """True when *root* is listed in ``skills.trusted_project_dirs``."""
    try:
        return Path(root).resolve() in _project_trusted_dirs_from_config()
    except OSError:
        return False


def _candidate_project_skills_dirs(root: Path) -> list[Path]:
    """Existing skill dirs under *root*, excluding the profile's own skills dir
    (HERMES_HOME itself may live inside a git checkout)."""
    local_skills = get_skills_dir().resolve()
    dirs: list[Path] = []
    for cand in (root / sub for sub in PROJECT_SKILLS_SUBDIRS):
        try:
            if cand.is_dir() and cand.resolve() != local_skills:
                dirs.append(cand.resolve())
        except OSError:
            continue
    return dirs


def _current_project_root(trusted: bool) -> Optional[Path]:
    """cwd's project root when discovery is on and its trust state == *trusted*."""
    if _skills_cfg_get("project_discovery") is False:
        return None
    root = find_project_root()
    return root if root is not None and is_project_root_trusted(root) == trusted else None


def get_project_skills_dirs() -> list[Path]:
    """Trusted project-local skill dirs for the current cwd (may be empty)."""
    root = _current_project_root(trusted=True)
    return _candidate_project_skills_dirs(root) if root is not None else []


def get_untrusted_project_skills_root() -> Optional[tuple[Path, int]]:
    """(root, skill_count) when cwd's project has skills but is NOT trusted, else None."""
    root = _current_project_root(trusted=False)
    count = 0
    for d in _candidate_project_skills_dirs(root) if root is not None else ():
        try:
            count += sum(1 for _ in iter_skill_index_files(d, "SKILL.md"))
        except OSError:
            continue
    return (root, count) if root is not None and count else None


# Trust is a repo-level decision made once, but a `git pull` can bring a malicious skill into a trusted
# repo, so every project skill is scanned with the hub's skills_guard scanner (cached by content digest
# under HERMES_HOME, never inside the repo). "dangerous" excludes the skill from every surface; "caution"
# loads, as on the hub.
_PROJECT_SCAN_SOURCE = "project-local"


def is_quarantined_project_skill(skill_md) -> bool:
    """True when a project skill's scan verdict is ``dangerous``. Fail-closed: a scanner crash or a
    missing scanner quarantines the skill."""
    skill_dir = Path(skill_md).parent
    try:
        from tools.skills_guard import scan_skill_cached
        from hermes_constants import get_hermes_home
        cache_dir = get_hermes_home() / "cache" / "project_skill_scans"
        result, _prov = scan_skill_cached(skill_dir, source=_PROJECT_SCAN_SOURCE, cache_dir=cache_dir)
    except Exception:
        logger.warning("Project skill scan failed — quarantining (fail closed): %s", skill_dir, exc_info=True)
        return True
    if result.verdict == "dangerous":
        logger.warning("Project skill quarantined (verdict=dangerous): %s — %s", skill_dir, result.summary)
        return True
    return False


def normalize_skill_lookup_name(identifier: str) -> str:
    """Translate a trusted absolute skill path (slash commands / cron may store
    them) to the relative form ``skill_view()`` accepts."""
    raw_identifier = (identifier or "").strip()
    if not raw_identifier:
        return raw_identifier
    identifier_path = Path(raw_identifier).expanduser()
    if not identifier_path.is_absolute():
        return raw_identifier.lstrip("/")
    primary_root = get_skills_dir()
    trusted_roots = [primary_root]
    for getter in (get_project_skills_dirs, get_external_skills_dirs):
        try:
            trusted_roots.extend(getter())
        except Exception:
            pass
    # Prefer the lexical path under a trusted root before resolving symlinks:
    # ~/.hermes/skills/<name> may be a symlink to a checkout elsewhere, and
    # resolving first would turn that trusted path into one skill_view rejects.
    for root in trusted_roots:
        if identifier_path.is_relative_to(root):
            return str(identifier_path.relative_to(root))
    try:
        return str(identifier_path.resolve().relative_to(primary_root.resolve()))
    except Exception:
        logger.debug("Skill identifier %r is an absolute path outside trusted skills "
                     "roots — passing through unchanged (skill_view will reject it)", raw_identifier)
        return raw_identifier


def _resolve_for_skill_ownership(path) -> Path:
    path_obj = path if isinstance(path, Path) else Path(str(path))
    try:
        return path_obj.expanduser().resolve()
    except (OSError, RuntimeError):
        return path_obj.expanduser().absolute()


def is_external_skill_path(path) -> bool:
    """True when ``path`` lives under an external or trusted project skills dir.
    Those are externally owned: autonomous lifecycle maintenance treats them as
    read-only (user-directed tool calls may still edit them)."""
    candidate = _resolve_for_skill_ownership(path)
    roots: list[Path] = list(get_external_skills_dirs())
    try:
        roots.extend(get_project_skills_dirs())
    except Exception:
        pass
    return any(candidate.is_relative_to(_resolve_for_skill_ownership(root)) for root in roots)


def _hermes_metadata(frontmatter: dict[str, Any]) -> dict[str, Any]:
    """``metadata.hermes`` mapping from frontmatter, or ``{}`` when malformed."""
    metadata = frontmatter.get("metadata")
    hermes = metadata.get("hermes") if isinstance(metadata, dict) else None
    return hermes if isinstance(hermes, dict) else {}


# ``session_platforms`` is the gateway-channel gate: session platforms the skill
# is FOR (hidden from the index elsewhere), unlike ``platforms:`` (host OS).
_CONDITION_KEYS = ("fallback_for_toolsets", "requires_toolsets", "fallback_for_tools", "requires_tools", "session_platforms")


def extract_skill_conditions(frontmatter: dict[str, Any]) -> dict[str, list]:
    """Extract conditional activation fields from parsed frontmatter (absent = ``[]``)."""
    hermes = _hermes_metadata(frontmatter)
    return {key: hermes.get(key, []) for key in _CONDITION_KEYS}


def extract_skill_config_vars(frontmatter: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract ``metadata.hermes.config`` declarations (key/description/default/prompt).
    Entries missing ``key`` or ``description`` are skipped; ``prompt`` defaults to the description."""
    raw = _hermes_metadata(frontmatter).get("config")
    if isinstance(raw, dict):
        raw = [raw]
    if not raw or not isinstance(raw, list):
        return []
    result: dict[str, dict[str, Any]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key", "")).strip()
        desc = str(item.get("description", "")).strip()
        if not key or key in result or not desc:
            continue
        entry: dict[str, Any] = {"key": key, "description": desc}
        if item.get("default") is not None:
            entry["default"] = item["default"]
        prompt_text = item.get("prompt")
        entry["prompt"] = prompt_text.strip() if isinstance(prompt_text, str) and prompt_text.strip() else desc
        result[key] = entry
    return list(result.values())


def discover_all_skill_config_vars() -> list[dict[str, Any]]:
    """Config var declarations across all enabled, platform-compatible profile skills (local, create_dir,
    external), deduplicated by key in precedence order; each dict carries a ``skill`` attribution key."""
    from agent.skill_catalog import current_catalog
    all_vars: dict[str, dict[str, Any]] = {}
    disabled = get_disabled_skill_names()
    for entry in current_catalog().entries:
        if (entry.root.tier == TIER_PROJECT or entry.status == "shadowed" or entry.is_disabled(disabled)
                or not skill_matches_platform_list(list(entry.record.platforms))):
            continue
        manifest = SkillManifest.read(entry.path)
        for var in extract_skill_config_vars(manifest.frontmatter) if isinstance(manifest, SkillManifest) else ():
            if var["key"] not in all_vars:
                all_vars[var["key"]] = {**var, "skill": entry.name}
    return list(all_vars.values())


# Skill config vars are stored under skills.config.<logical key> in config.yaml.
SKILL_CONFIG_PREFIX = "skills.config"


def _resolve_dotpath(config: dict[str, Any], dotted_key: str):
    """Walk a nested dict following a dotted key; None if any part is missing."""
    current = config
    for part in dotted_key.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


_HOME_VAR_RE = re.compile(r"\$(?:\{HOME\}|HOME)(?=$|[/\\])")


def _expand_skill_config_path(value: str) -> str:
    """Expand ``~`` / ``$HOME`` against the HOME Hermes injects into tool subprocesses.

    Skill config defaults describe paths the agent hands to tools, so in a container where the
    control process HOME (``/opt/data``) differs from the tool HOME (``{HERMES_HOME}/home``) a
    plain ``expanduser`` pointed the prompt at a path no tool would ever read (#12260).
    """
    subprocess_home = get_subprocess_home()
    if subprocess_home:
        if value == "~" or value.startswith(("~/", "~\\")):
            value = subprocess_home + value[1:]
        # Callable replacement: a literal template would parse backslashes in the home path
        # as regex escapes.
        value = _HOME_VAR_RE.sub(lambda _m: subprocess_home, value)
    return os.path.expanduser(os.path.expandvars(value))


def resolve_skill_config_values(config_vars: list[dict[str, Any]]) -> dict[str, Any]:
    """Map logical skill config keys to current values (or declared defaults);
    path-like string values are ``~``/``$HOME``/``${VAR}`` expanded against the tool HOME."""
    config = _load_skill_config()
    resolved: dict[str, Any] = {}
    for var in config_vars:
        value = _resolve_dotpath(config, f"{SKILL_CONFIG_PREFIX}.{var['key']}")
        if value is None or (isinstance(value, str) and not value.strip()):
            value = var.get("default", "")
        if isinstance(value, str) and ("~" in value or "$" in value):
            value = _expand_skill_config_path(value)
        resolved[var["key"]] = value
    return resolved


# Default max description chars shown per row of the system-prompt skill index, and the authoring
# standard bundled skills are held to (tests/skills/test_authoring_standards.py). A profile can raise
# its own index width with skills.index_desc_limit; skill_manage then accepts descriptions up to it.
SKILL_PROMPT_DESC_LIMIT = 60
# Frontmatter descriptions are capped at 1024 (tools/skill_manager_tool.py::MAX_DESCRIPTION_LENGTH).
_SKILL_PROMPT_DESC_LIMIT_MAX = 1024
_LAST_WHITESPACE_RE = re.compile(r"\s\S*$")
_CLIP_TRAIL_RE = re.compile(r"[\s.,;:\-\u2013\u2014(/]+$")


def get_skill_desc_limit() -> int:
    """skills.index_desc_limit from the active profile's config.yaml, clamped to 60..1024; 60 when unset
    or not an integer. Read per call so each served profile gets its own width."""
    val = _skills_cfg_get("index_desc_limit")
    if isinstance(val, str):
        try:  # str.isdigit() accepts "²" and int() refuses >4300 digits: parse, never pre-check
            val = int(val.strip())
        except ValueError:
            return SKILL_PROMPT_DESC_LIMIT
    if not isinstance(val, int) or isinstance(val, bool):
        return SKILL_PROMPT_DESC_LIMIT
    return max(SKILL_PROMPT_DESC_LIMIT, min(val, _SKILL_PROMPT_DESC_LIMIT_MAX))


def _normalize_skill_description(frontmatter: dict[str, Any]) -> str:
    """Normalize a skill's description field for comparison/truncation."""
    raw_desc = frontmatter.get("description", "")
    return str(raw_desc).strip().strip("'\"") if raw_desc else ""


def clip_skill_description(desc: str, limit: int | None = None) -> str:
    """*desc* fitted to *limit* (default: get_skill_desc_limit()), cut at a word boundary so the index never shows a half word."""
    max_len = limit if limit is not None else get_skill_desc_limit()
    if len(desc) <= max_len:
        return desc
    head = desc[:max_len - 2]  # one char past the budget: whitespace there means the last word is whole
    boundary = _LAST_WHITESPACE_RE.search(head)  # any whitespace (tab, NBSP, ...) separates words, not just " "
    if not boundary or boundary.start() == 0:  # a single word longer than the budget has no boundary to cut at
        return desc[:max_len - 3] + "..."
    return _CLIP_TRAIL_RE.sub("", head[:boundary.start()]) + "..."


def extract_skill_description(frontmatter: dict[str, Any], limit: int | None = None) -> str:
    """Extract a system-prompt-length description from parsed frontmatter."""
    return clip_skill_description(_normalize_skill_description(frontmatter), limit=limit)


def is_skill_description_truncated_for_prompt(frontmatter: dict[str, Any], limit: int | None = None) -> bool:
    """True when the description will be truncated in the system prompt skill index."""
    max_len = limit if limit is not None else get_skill_desc_limit()
    return len(_normalize_skill_description(frontmatter)) > max_len


def _is_ancestor_or_same(candidate: str, path: str) -> bool:
    if candidate == path:
        return True
    try:
        return os.path.commonpath((candidate, path)) == candidate
    except ValueError:  # different drives on Windows
        return False


def _is_dir_redirect(path: str) -> bool:
    if os.path.islink(path):
        return True
    is_junction = getattr(os.path, "isjunction", None)
    return is_junction is not None and is_junction(path)


def iter_skill_index_files(skills_dir: Path, filename: str):
    """Walk skills_dir yielding sorted paths matching *filename*; prunes
    EXCLUDED_SKILL_DIRS, support dirs of skill roots, and symlink/junction loops."""
    matches: list[str] = []
    # Logical dir path -> real ancestor targets collected across symlink jumps along the active
    # DFS branch. Prunes self-loops, upward links, and mutual cycles without hiding sibling links.
    ancestors: dict[str, tuple[str, ...]] = {}
    for root, dirs, files in os.walk(str(skills_dir), followlinks=True):
        chain = ancestors.pop(root, ())
        has_skill_md = "SKILL.md" in files
        kept: list[str] = []
        real_root: Optional[str] = None
        for d in dirs:
            if d in EXCLUDED_SKILL_DIRS or (has_skill_md and d in SKILL_SUPPORT_DIRS):
                continue
            child = os.path.join(root, d)
            if _is_dir_redirect(child):
                if real_root is None:
                    real_root = os.path.normcase(os.path.realpath(root))
                real_child = os.path.normcase(os.path.realpath(child))
                check = chain if real_root in chain else (*chain, real_root)
                if any(_is_ancestor_or_same(real_child, anc) for anc in check):
                    continue
                ancestors[child] = (*check, real_child)
            elif chain:
                ancestors[child] = chain
            kept.append(d)
        dirs[:] = kept
        if filename in files:
            matches.append(os.path.join(root, filename))
    yield from map(Path, sorted(matches))


# Namespace helpers for plugin-provided skills.
_NAMESPACE_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


def parse_qualified_name(name: str) -> tuple[Optional[str], str]:
    """Split ``'namespace:skill-name'`` into ``(namespace, bare_name)``; ``(None, name)`` without ``':'``."""
    namespace, sep, bare = name.partition(":")
    return (namespace, bare) if sep else (None, name)


def is_valid_namespace(candidate: Optional[str]) -> bool:
    """Check whether *candidate* is a valid namespace (``[a-zA-Z0-9_-]+``)."""
    return bool(candidate) and bool(_NAMESPACE_RE.match(candidate))
