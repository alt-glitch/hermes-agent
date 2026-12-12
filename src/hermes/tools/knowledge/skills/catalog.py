"""The skill catalog: every on-disk skill under the active roots, parsed once and resolved once.

skills_list, skill_view and the prompt index all resolve names here, so they agree on root
precedence (trusted project < local < skills.create_dir < skills.external_dirs; the lower tier wins), on same-tier
ambiguity and on what is excluded. Parsing goes through a reader the caller may pass: the prompt
index passes one backed by an on-disk cache of parsed records (`snapshot`).
"""

import hashlib
import logging
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePath
from typing import Literal

from hermes.core.fs import read_regular_bytes
from hermes.tools.knowledge.skills import project
from hermes.tools.knowledge.skills.manifest import Manifest, ManifestError, read_manifest, strings
from hermes.tools.knowledge.skills.settings import SkillSettings

logger = logging.getLogger(__name__)

Status = Literal["unique", "ambiguous", "shadowed"]
TIER_PROJECT, TIER_LOCAL, TIER_CREATE_DIR, TIER_EXTERNAL = range(4)
EXCLUDED_DIRS = frozenset((
    ".git", ".github", ".hub", ".archive", ".curator_backups", ".locks", ".hermes-dist",
    ".venv", "venv", "node_modules", "site-packages", "__pycache__",
    ".tox", ".nox", ".pytest_cache", ".mypy_cache", ".ruff_cache",
))
# Progressive-disclosure dirs inside a skill: loaded through skill_view(file_path=...), never skills.
SUPPORT_DIRS = frozenset(("references", "templates", "assets", "scripts"))
_CONDITION_KEYS = ("fallback_for_toolsets", "requires_toolsets", "fallback_for_tools", "requires_tools",
                   "session_platforms")


def is_excluded_path(path: Path | str, *, root: Path | None = None) -> bool:
    """VCS/dependency/cache dirs, or a support dir sitting directly inside a skill (a relative
    *path* is checked against *root*)."""
    parts = PurePath(str(path)).parts
    if any(part in EXCLUDED_DIRS for part in parts):
        return True
    p = Path(str(path))
    base = root if root is not None and not p.is_absolute() else Path()
    return any(part in SUPPORT_DIRS and (base / Path(*parts[:i]) / "SKILL.md").exists()
               for i, part in enumerate(parts[:-1]) if i > 0)


def _redirects(path: str) -> bool:
    return os.path.islink(path) or bool(getattr(os.path, "isjunction", lambda _p: False)(path))


def _ancestor_or_same(candidate: str, path: str) -> bool:
    try:
        return candidate == path or os.path.commonpath((candidate, path)) == candidate
    except ValueError:
        return False


def iter_skill_files(root: Path, filename: str = "SKILL.md", *, follow: bool = True) -> Iterator[Path]:
    """Sorted *filename* matches under *root*, following symlinks but pruning excluded dirs, the
    support dirs of a skill, and symlink loops (self, upward and mutual)."""
    matches: list[str] = []
    ancestors: dict[str, tuple[str, ...]] = {}
    for here, dirs, files in os.walk(str(root), followlinks=follow):
        chain = ancestors.pop(here, ())
        is_skill = "SKILL.md" in files
        kept, real_here = [], None
        for d in dirs:
            if d in EXCLUDED_DIRS or (is_skill and d in SUPPORT_DIRS):
                continue
            child = os.path.join(here, d)
            if _redirects(child):
                if not follow:
                    continue
                real_here = real_here or os.path.normcase(os.path.realpath(here))
                real_child = os.path.normcase(os.path.realpath(child))
                check = chain if real_here in chain else (*chain, real_here)
                if any(_ancestor_or_same(real_child, a) for a in check):
                    continue
                ancestors[child] = (*check, real_child)
            elif chain:
                ancestors[child] = chain
            kept.append(d)
        dirs[:] = kept
        if filename in files:
            matches.append(os.path.join(here, filename))
    yield from map(Path, sorted(matches))


@dataclass(frozen=True, slots=True)
class SkillRoot:
    tier: int
    path: Path
    plugin: str = ""

    def qualify(self, name: str) -> str:
        return f"{self.plugin}:{name}" if self.plugin else name


@dataclass(frozen=True, slots=True)
class SkillRecord:
    """What every listing needs from one SKILL.md; skill_view reads the file itself."""

    name: str
    description: str           # as written ("" when absent)
    summary: str               # first non-heading body line
    platforms: tuple[str, ...]
    environments: tuple[str, ...]
    requires_apps: tuple[str, ...]
    conditions: Mapping[str, tuple[str, ...]]

    @classmethod
    def of(cls, manifest: Manifest, dir_name: str) -> SkillRecord:
        fm, hermes = manifest.frontmatter, manifest.hermes
        return cls(
            name=manifest.name or dir_name, description=manifest.description, summary=manifest.body_summary(),
            platforms=manifest.platforms, environments=strings(fm.get("environments")),
            requires_apps=strings(fm.get("requires_apps")),
            conditions={k: strings(hermes.get(k, [])) for k in _CONDITION_KEYS})

    def index_description(self) -> str:
        return self.description.strip().strip("'\"")


@dataclass(frozen=True, slots=True)
class SkillEntry:
    root: SkillRoot
    path: Path                 # the SKILL.md
    rel: str                   # skill dir relative to its root ("." when the root is the skill)
    record: SkillRecord
    status: Status
    load_name: str | None      # the name skill_view resolves to exactly this copy; None when none does

    @property
    def name(self) -> str:
        return self.record.name

    @property
    def skill_dir(self) -> Path:
        return self.path.parent

    @property
    def parts(self) -> tuple[str, ...]:
        return () if self.rel == "." else tuple(self.rel.split("/"))

    @property
    def list_category(self) -> str | None:
        """skills_list's category: the top directory above the skill."""
        if self.root.plugin:
            return "plugin"
        return self.parts[0] if len(self.parts) >= 2 else None

    @property
    def index_category(self) -> str:
        """The prompt index's category: every directory above the skill; a top-level skill is its own."""
        if self.root.plugin:
            return "plugin"
        parts = self.parts
        return "general" if not parts else parts[0] if len(parts) == 1 else "/".join(parts[:-1])

    def is_disabled(self, disabled: frozenset[str]) -> bool:
        return self.name in disabled or (self.load_name is not None and self.load_name in disabled)

    def offerable(self, settings: SkillSettings) -> bool:
        r = self.record
        return settings.offerable(r.platforms, r.environments, r.requires_apps)


@dataclass(frozen=True, slots=True)
class Ambiguous:
    """Different skills share *name* in the winning tier: refused, never guessed."""

    name: str
    entries: tuple[SkillEntry, ...]

    @property
    def load_names(self) -> list[str]:
        return sorted({e.rel for e in self.entries if not e.root.plugin} - {self.name})


@dataclass(frozen=True, slots=True)
class Excluded:
    """A SKILL.md that is not a skill: its manifest was rejected."""

    root: SkillRoot
    rel: str
    name: str
    reason: str

    def answers(self, name: str) -> bool:
        if self.root.plugin:
            return name == self.root.qualify(self.name)
        return name in {self.rel, self.rel.rsplit("/", 1)[-1], self.name}


@dataclass(frozen=True, slots=True)
class Catalog:
    roots: tuple[SkillRoot, ...]
    entries: tuple[SkillEntry, ...]
    excluded: tuple[Excluded, ...]
    owners: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    winners: Mapping[str, int | None] = field(default_factory=dict)

    def lookup(self, name: str) -> SkillEntry | Ambiguous | None:
        """What *name* (declared name, directory name or root-relative path) resolves to."""
        idxs = self.owners.get(name)
        if not idxs:
            return None
        won = self.winners[name]
        if won is not None:
            return self.entries[won]
        top = min(self.entries[i].root.tier for i in idxs)
        return Ambiguous(name, tuple(self.entries[i] for i in idxs if self.entries[i].root.tier == top))

    def loadable(self) -> list[SkillEntry]:
        return [e for e in self.entries if e.load_name]

    def excluded_for(self, name: str) -> Excluded | None:
        return next((x for x in self.excluded if x.answers(name)), None)


def search_roots(settings: SkillSettings) -> tuple[SkillRoot, ...]:
    """Every root in precedence order; the local root is kept even when missing."""
    roots = [SkillRoot(TIER_PROJECT, d) for d in settings.project_dirs]
    roots.append(SkillRoot(TIER_LOCAL, settings.local))
    if settings.create_dir is not None and settings.create_dir.is_dir():
        roots.append(SkillRoot(TIER_CREATE_DIR, settings.create_dir))
    roots += [SkillRoot(TIER_EXTERNAL, d) for d in settings.external_dirs]
    unique: dict[Path, SkillRoot] = {}
    for root in roots:
        unique.setdefault(root.path, root)
    plugins = tuple(SkillRoot(TIER_EXTERNAL, path, plugin) for plugin, path in settings.plugin_dirs)
    return (*unique.values(), *plugins)


@dataclass(frozen=True, slots=True)
class SkillSetting:
    skill: str
    key: str
    description: str
    prompt: str
    default: str

    @property
    def path(self) -> tuple[str, ...]:
        return ("skills", "config", *self.key.split("."))


def _files(root: SkillRoot) -> Iterator[Path]:
    if root.plugin:
        yield from (path for path in iter_skill_files(root.path, follow=False) if not path.is_symlink())
    elif root.tier == TIER_PROJECT:
        yield from (path for path in iter_skill_files(root.path, follow=False) if project.eligible(path))
    else:
        yield from iter_skill_files(root.path)


def declared_settings(settings: SkillSettings, platform: str | None) -> list[SkillSetting]:
    """Visible config keys in root order. A higher priority skill wins each key."""
    disabled = settings.disabled_for(platform)
    found: dict[str, SkillSetting] = {}
    for root in search_roots(settings):
        for path in _files(root):
            manifest = read_manifest(path, lenient=True)
            if not isinstance(manifest, Manifest) or not settings.platform_ok(manifest.platforms):
                continue
            skill = root.qualify(manifest.name or path.parent.name)
            if skill in disabled:
                continue
            raw = manifest.hermes.get("config")
            for item in raw if isinstance(raw, list) else [raw]:
                if not isinstance(item, dict):
                    continue
                key = str(item.get("key", "")).strip()
                description = str(item.get("description", "")).strip()
                if key and description and key not in found:
                    prompt = str(item.get("prompt") or "").strip() or description
                    default = "" if item.get("default") is None else str(item["default"])
                    found[key] = SkillSetting(skill, key, description, prompt, default)
    return list(found.values())


Row = tuple[SkillRoot, str, SkillRecord, Path]


def _provably_same(paths: list[Path]) -> bool:
    """One file seen twice, or byte-identical copies: anything else is two skills sharing a name."""
    try:
        return len({os.path.realpath(p) for p in paths}) == 1 or len(
            {hashlib.sha256(read_regular_bytes(p)).hexdigest() for p in paths}) == 1
    except OSError:
        return False


def _pick(rows: list[Row], idxs: list[int]) -> int | None:
    """The lowest tier wins; inside it a lone copy wins, identical copies under one root resolve to
    the shallowest, and anything else is ambiguous (None)."""
    top = min(rows[i][0].tier for i in idxs)
    contenders = [i for i in idxs if rows[i][0].tier == top]
    if len(contenders) == 1:
        return contenders[0]
    if len({rows[i][0] for i in contenders}) == 1 and _provably_same([rows[i][3] for i in contenders]):
        ranked = sorted(contenders, key=lambda i: len(rows[i][1].split("/")))
        if len(rows[ranked[0]][1].split("/")) != len(rows[ranked[1]][1].split("/")):
            return ranked[0]
    return None


def _resolve(rows: list[Row]) -> tuple[list[SkillEntry], dict[str, tuple[int, ...]], dict[str, int | None]]:
    owners: dict[str, list[int]] = {}
    for i, (root, rel, record, _path) in enumerate(rows):
        # Plugin aliases never shadow a local skill or answer to an unqualified directory name.
        aliases = {record.name} if root.plugin else {record.name, rel.rsplit("/", 1)[-1], rel}
        for alias in aliases:
            owners.setdefault(alias, []).append(i)
    winners = {alias: _pick(rows, idxs) for alias, idxs in owners.items()}
    entries = []
    for i, (root, rel, record, path) in enumerate(rows):
        higher = [j for j in owners[record.name] if rows[j][0].tier < root.tier]
        if higher or winners[record.name] not in (None, i):
            status, load_name = "shadowed", None
            if higher and not any(_provably_same([path, rows[j][3]]) for j in higher):
                logger.warning("Skill '%s' at %s is shadowed by a higher-precedence copy", record.name, path)
        elif winners[record.name] == i:
            status, load_name = "unique", record.name
        else:
            status, load_name = "ambiguous", rel if not root.plugin and winners[rel] == i else None
        entries.append(SkillEntry(root, path, rel, record, status, load_name))
    return entries, {k: tuple(v) for k, v in owners.items()}, winners


Reader = Callable[[Path, os.stat_result], SkillRecord | ManifestError]


def read_record(path: Path, _st: os.stat_result) -> SkillRecord | ManifestError:
    manifest = read_manifest(path, lenient=True)
    return manifest if isinstance(manifest, ManifestError) else SkillRecord.of(manifest, path.parent.name)


def load_catalog(settings: SkillSettings, read: Reader = read_record) -> Catalog:
    """Walk every root, parse each SKILL.md once (through *read*, given the file's stat), and resolve names."""
    walks = []
    for root in search_roots(settings):
        files = []
        for md in _files(root):
            try:
                st = os.stat(md)
            except OSError:
                continue
            files.append((md.relative_to(root.path).as_posix(), st))
        walks.append((root, files))
    # One file reached by several paths (a symlinked view) is one skill: the lowest tier's shallowest path.
    chosen: dict[tuple[str, int, int], tuple[int, int, str]] = {}
    for root, files in walks:
        for rel_md, st in files:
            rank, ident = (root.tier, len(rel_md.split("/")), rel_md), (root.plugin, st.st_dev, st.st_ino)
            if ident not in chosen or rank < chosen[ident]:
                chosen[ident] = rank
    rows: list[Row] = []
    excluded: list[Excluded] = []
    for root, files in walks:
        for rel_md, st in files:
            if chosen[(root.plugin, st.st_dev, st.st_ino)] != (root.tier, len(rel_md.split("/")), rel_md):
                continue
            path, rel = root.path / rel_md, PurePath(rel_md).parent.as_posix()
            parsed = read(path, st)
            if isinstance(parsed, ManifestError):
                logger.warning("Skipping skill %s: %s", path, parsed)
                excluded.append(Excluded(root, rel, path.parent.name, parsed.reason))
            elif root.plugin:
                if not parsed.name.isascii() or not parsed.name.replace("-", "").replace("_", "").isalnum():
                    excluded.append(Excluded(root, rel, parsed.name, "invalid plugin skill name"))
                    continue
                rows.append((root, rel, replace(parsed, name=root.qualify(parsed.name)), path))
            else:
                rows.append((root, rel, parsed, path))
    entries, owners, winners = _resolve(rows)
    return Catalog(tuple(r for r, _ in walks), tuple(entries), tuple(excluded), owners, winners)
