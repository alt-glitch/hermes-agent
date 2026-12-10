"""The skill catalog: every on-disk skill under the active roots, parsed once and resolved once.

skills_list, skill_view, skill_manage, the slash-command map and the system-prompt index all
resolve names here, so they agree on root precedence (trusted project < local < skills.create_dir
< skills.external_dirs; the lower tier wins), on same-tier ambiguity and on what is disabled.

A catalog is keyed by the state of its roots: each root's tier and path and every SKILL.md's stat
stamp, found by one directory walk. A changed key rebuilds the catalog. The parsed rows live in
one file under the home (``.skills_prompt_snapshot.json``), so a fresh process parses only the
SKILL.md files whose stamp changed since that file was written.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import threading
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

from agent.skill_utils import (
    TIER_PROJECT, ManifestError, SkillManifest, extract_skill_conditions, get_disabled_skill_names,
    get_skill_search_roots, is_quarantined_project_skill, iter_skill_index_files, skill_matches_apps_list,
    skill_matches_environment_list, skill_matches_platform_list,
)

logger = logging.getLogger(__name__)

Status = Literal["unique", "ambiguous", "shadowed"]
Stamp = tuple[int, int, int, int, int]  # st_dev, st_ino, st_size, st_mtime_ns, st_ctime_ns

# Format of the rows file. 1..5 were the prompt builder's index snapshot (same path); 6 holds catalog rows.
_ROWS_VERSION = 6
_ROWS_FILE = ".skills_prompt_snapshot.json"
_MEMO_MAX = 16  # catalogs kept in memory: one per (profile, project) a long-lived gateway serves


@dataclass(frozen=True, slots=True)
class SkillRoot:
    tier: int
    path: Path


@dataclass(frozen=True, slots=True)
class SkillRecord:
    """What every listing needs from one SKILL.md; skill_view reads the file itself."""
    name: str                  # declared name, else the directory name
    description: str           # frontmatter description as written ("" when absent)
    summary: str               # first non-heading body line
    platforms: tuple[str, ...]
    environments: tuple[str, ...]
    requires_apps: tuple[str, ...]
    conditions: dict[str, tuple[str, ...]]  # metadata.hermes activation conditions

    @classmethod
    def of(cls, manifest: SkillManifest, dir_name: str) -> SkillRecord:
        def strings(value) -> tuple[str, ...]:
            items = value if isinstance(value, list) else [value] if value else []
            return tuple(s for s in (str(v).strip() for v in items) if s)
        fm = manifest.frontmatter
        return cls(
            name=manifest.name or dir_name, description=manifest.description, summary=manifest.body_summary(),
            platforms=manifest.platforms, environments=strings(fm.get("environments")),
            requires_apps=strings(fm.get("requires_apps")),
            conditions={k: strings(v) for k, v in extract_skill_conditions(fm).items()})

    def offerable(self) -> bool:
        """The offer-time gates: host OS (hard), runtime environment and required apps."""
        return (skill_matches_platform_list(list(self.platforms)) and skill_matches_environment_list(self.environments)
                and skill_matches_apps_list(self.requires_apps))

    def index_description(self) -> str:
        return self.description.strip().strip("'\"")


@dataclass(frozen=True, slots=True)
class SkillEntry:
    root: SkillRoot
    path: Path                 # the SKILL.md
    rel: str                   # the skill directory relative to its root ("." when the root is the skill)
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
        return self.parts[0] if len(self.parts) >= 2 else None

    @property
    def index_category(self) -> str:
        """The prompt index's category: every directory above the skill; a top-level skill is its own."""
        parts = self.parts
        return "general" if not parts else parts[0] if len(parts) == 1 else "/".join(parts[:-1])

    def is_disabled(self, disabled: frozenset[str] | set[str]) -> bool:
        """``skills.disabled`` names a skill by its declared name or by the exact path that is its load name."""
        return self.name in disabled or (self.load_name is not None and self.load_name in disabled)


@dataclass(frozen=True, slots=True)
class Ambiguous:
    """Different skills share *name* in the winning tier: refused, never guessed."""
    name: str
    entries: tuple[SkillEntry, ...]

    @property
    def load_names(self) -> list[str]:
        return sorted({e.rel for e in self.entries} - {self.name})


@dataclass(frozen=True, slots=True)
class Excluded:
    """A SKILL.md that is not a skill: its manifest was rejected or its project scan quarantined it."""
    root: SkillRoot
    rel: str
    name: str
    reason: str
    quarantined: bool = False

    def answers(self, name: str) -> bool:
        return name in {self.rel, self.rel.rsplit("/", 1)[-1], self.name}


@dataclass(slots=True)
class Catalog:
    key: str
    roots: tuple[SkillRoot, ...]
    entries: tuple[SkillEntry, ...]
    excluded: tuple[Excluded, ...]
    _owners: dict[str, list[int]] = field(default_factory=dict)
    _winners: dict[str, int | None] = field(default_factory=dict)
    views: dict = field(default_factory=dict)  # derived views (slash maps) memoized with the catalog

    def lookup(self, name: str) -> SkillEntry | Ambiguous | None:
        """What *name* (declared name, directory name or root-relative path) resolves to."""
        idxs = self._owners.get(name)
        if not idxs:
            return None
        won = self._winners[name]
        if won is not None:
            return self.entries[won]
        top = min(self.entries[i].root.tier for i in idxs)
        return Ambiguous(name, tuple(self.entries[i] for i in idxs if self.entries[i].root.tier == top))

    def loadable(self) -> list[SkillEntry]:
        return [e for e in self.entries if e.load_name]

    def excluded_for(self, name: str) -> Excluded | None:
        return next((x for x in self.excluded if x.answers(name)), None)


def disabled_skill_names(platform: str | None = None) -> frozenset[str]:
    return frozenset(get_disabled_skill_names(platform))


# --- walking the roots ----------------------------------------------------------------------------

# One walk per root per pass: the gateway's change watcher signs many scopes that share a root.
_WALK_MEMO: contextvars.ContextVar[dict | None] = contextvars.ContextVar("skill_walk_memo", default=None)


@contextmanager
def walk_memo():
    """Walk each root once for the duration of one pass (the memo must not outlive the pass)."""
    token = _WALK_MEMO.set({})
    try:
        yield
    finally:
        _WALK_MEMO.reset(token)


def _walk(root: SkillRoot) -> tuple[tuple[str, Stamp], ...]:
    """``(SKILL.md path relative to the root, stat stamp)`` for every skill file under *root*."""
    memo = _WALK_MEMO.get()
    if memo is not None and root.path in memo:
        return memo[root.path]
    found = []
    for skill_md in iter_skill_index_files(root.path, "SKILL.md"):
        try:
            st = os.stat(skill_md)
        except OSError:
            continue
        found.append((skill_md.relative_to(root.path).as_posix(),
                      (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)))
    walked = tuple(found)
    if memo is not None:
        memo[root.path] = walked
    return walked


def search_roots(local: Path | None = None) -> tuple[SkillRoot, ...]:
    return tuple(SkillRoot(tier, Path(path)) for tier, path in get_skill_search_roots(local))


def _signature(walks: list[tuple[SkillRoot, tuple]]) -> str:
    raw = json.dumps([[_ROWS_VERSION, r.tier, str(r.path), files] for r, files in walks])
    return hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()


def catalog_key(local: Path | None = None) -> str:
    """The key the catalog for the current scope has now (one walk, no parsing)."""
    return _signature([(root, _walk(root)) for root in search_roots(local)])


# --- the rows file --------------------------------------------------------------------------------

def _rows_path() -> Path:
    from hermes_constants import get_hermes_home
    return get_hermes_home() / _ROWS_FILE


def _load_rows() -> dict[str, dict]:
    try:
        data = json.loads(_rows_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data.get("files", {}) if isinstance(data, dict) and data.get("version") == _ROWS_VERSION else {}


def _save_rows(rows: dict[str, dict]) -> None:
    from utils import atomic_json_write
    try:
        atomic_json_write(_rows_path(), {"version": _ROWS_VERSION, "files": rows}, indent=None)
    except (OSError, TypeError, ValueError) as e:
        logger.debug("Could not write the skill rows file: %s", e)


def _record_from_row(row: dict) -> SkillRecord | str:
    if "error" in row:
        return row["error"]
    data = dict(row["record"])
    for key in ("platforms", "environments", "requires_apps"):
        data[key] = tuple(data[key])
    data["conditions"] = {k: tuple(v) for k, v in data["conditions"].items()}
    return SkillRecord(**data)


def _parse(path: Path) -> SkillRecord | str:
    manifest = SkillManifest.read(path)
    if isinstance(manifest, ManifestError):
        logger.warning("Skipping skill %s: %s", path, manifest)
        return manifest.reason
    return SkillRecord.of(manifest, path.parent.name)


def _read_records(walks: list[tuple[SkillRoot, tuple]]) -> dict[str, SkillRecord | str]:
    """Records for every walked SKILL.md: from the rows file where the stamp still matches, else parsed."""
    cached = _load_rows()
    records: dict[str, SkillRecord | str] = {}
    rows: dict[str, dict] = {}
    changed = False
    for root, files in walks:
        for rel, stamp in files:
            key = str(root.path / rel)
            if key in records:
                continue
            row = cached.get(key)
            if row is not None and row.get("stamp") == list(stamp):
                rows[key], records[key] = row, _record_from_row(row)
                continue
            changed = True
            records[key] = parsed = _parse(root.path / rel)
            rows[key] = {"stamp": list(stamp), **({"error": parsed} if isinstance(parsed, str) else {"record": asdict(parsed)})}
    if changed or rows.keys() != cached.keys():
        _save_rows(rows)
    return records


# --- resolution -----------------------------------------------------------------------------------

def _provably_same(paths: list[Path]) -> bool:
    """One file seen twice, or byte-identical copies: anything else is two skills sharing a name."""
    try:
        return len({os.path.realpath(p) for p in paths}) == 1 or len(
            {hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in paths}) == 1
    except OSError:
        return False


def _pick(rows: list[tuple[SkillRoot, str, SkillRecord, Path]], idxs: list[int]) -> int | None:
    """The lowest tier wins; inside it a lone copy wins, identical copies under one root resolve to the
    shallowest, and anything else is ambiguous (None)."""
    top = min(rows[i][0].tier for i in idxs)
    contenders = [i for i in idxs if rows[i][0].tier == top]
    if len(contenders) == 1:
        return contenders[0]
    if len({rows[i][0] for i in contenders}) == 1 and _provably_same([rows[i][3] for i in contenders]):
        ranked = sorted(contenders, key=lambda i: len(rows[i][1].split("/")))
        if len(rows[ranked[0]][1].split("/")) != len(rows[ranked[1]][1].split("/")):
            return ranked[0]
    return None


def _resolve(rows: list[tuple[SkillRoot, str, SkillRecord, Path]]) -> tuple[list[SkillEntry], dict, dict]:
    owners: dict[str, list[int]] = {}
    for i, (_root, rel, record, _path) in enumerate(rows):
        for alias in {record.name, rel.rsplit("/", 1)[-1], rel}:
            owners.setdefault(alias, []).append(i)
    winners = {alias: _pick(rows, idxs) for alias, idxs in owners.items()}
    entries = []
    for i, (root, rel, record, path) in enumerate(rows):
        higher = [j for j in owners[record.name] if rows[j][0].tier < root.tier]
        if higher or winners[record.name] not in (None, i):
            status, load_name = "shadowed", None
            if higher and not any(_provably_same([path, rows[j][3]]) for j in higher):
                logger.warning("Skill '%s' at %s is shadowed by a higher-precedence copy "
                               "(project > local > create_dir > external_dirs)", record.name, path)
        elif winners[record.name] == i:
            status, load_name = "unique", record.name
        else:
            status, load_name = "ambiguous", rel if winners[rel] == i else None
        entries.append(SkillEntry(root, path, rel, record, status, load_name))
    return entries, owners, winners


def _build(key: str, walks: list[tuple[SkillRoot, tuple]]) -> Catalog:
    records = _read_records(walks)
    # One file reached by several paths (a symlinked view) is one skill: the lowest tier's shallowest path.
    chosen: dict[tuple[int, int], tuple] = {}
    for root, files in walks:
        for rel_md, stamp in files:
            rank = (root.tier, len(rel_md.split("/")), rel_md)
            if stamp[:2] not in chosen or rank < chosen[stamp[:2]]:
                chosen[stamp[:2]] = rank
    rows: list[tuple[SkillRoot, str, SkillRecord, Path]] = []
    excluded: list[Excluded] = []
    for root, files in walks:
        for rel_md, stamp in files:
            path, rel = root.path / rel_md, Path(rel_md).parent.as_posix()
            record = records[str(path)]
            if isinstance(record, str):
                excluded.append(Excluded(root, rel, path.parent.name, record))
            elif root.tier == TIER_PROJECT and is_quarantined_project_skill(path):
                excluded.append(Excluded(root, rel, record.name, "quarantined", quarantined=True))
            elif chosen[stamp[:2]] == (root.tier, len(rel_md.split("/")), rel_md):
                rows.append((root, rel, record, path))
    entries, owners, winners = _resolve(rows)
    return Catalog(key, tuple(r for r, _ in walks), tuple(entries), tuple(excluded), owners, winners)


_memo: OrderedDict[str, Catalog] = OrderedDict()
_memo_lock = threading.Lock()


def current_catalog(local: Path | None = None) -> Catalog:
    """The catalog of the current scope (profile home, project, config); *local* overrides the profile
    skills directory. Rebuilt only when a root or a SKILL.md changed."""
    walks = [(root, _walk(root)) for root in search_roots(local)]
    key = _signature(walks)
    with _memo_lock:
        catalog = _memo.get(key)
        if catalog is not None:
            _memo.move_to_end(key)
            return catalog
    catalog = _build(key, walks)
    with _memo_lock:
        _memo[key] = catalog
        while len(_memo) > _MEMO_MAX:
            _memo.popitem(last=False)
    return catalog


def forget_catalogs() -> None:
    """Drop the in-memory catalogs: the next lookup walks the roots and checks the rows file again."""
    with _memo_lock:
        _memo.clear()
