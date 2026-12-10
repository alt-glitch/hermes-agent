"""Seed and update the repo's bundled skills in a home, tracked by ``skills/.bundled_manifest``.

The manifest is shared with the old tree, so its format and rules are the old ones exactly: one
``name:md5`` line per skill, sorted (a v1 bare-name line migrates by baselining the user's copy).
A NEW skill is copied and recorded; an EXISTING one is updated only when the bundled copy changed
AND the user's copy still hashes to the recorded origin (else it is user-modified and kept); a
skill the user DELETED is not re-added; an entry whose skill left the bundle is dropped once no
active or archived copy remains. A synced home costs one hash of the bundled tree (~10 ms), so
there is no stamp file to keep in step.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import stat
import sys
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.fs import atomic_write

from hermes.tools.skills.catalog import is_excluded_path
from hermes.tools.skills.manifest import skill_name_of
from hermes.tools.skills.settings import ESSENTIAL_SKILLS, SkillSettings

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.home import Home

logger = logging.getLogger(__name__)

NO_BUNDLED_SKILLS_MARKER = ".no-bundled-skills"
MANIFEST = ".bundled_manifest"
# Generated runtime state, never generic cache/ or dotfiles: updater ownership, not a security policy.
_RUNTIME_CACHE_DIRS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})


def bundled_skills_dir(environ: Mapping[str, str]) -> Path:
    """``HERMES_BUNDLED_SKILLS`` (package-manager wrappers), else the repo's ``skills/``."""
    override = environ.get("HERMES_BUNDLED_SKILLS", "").strip()
    return Path(override) if override else Path(__file__).resolve().parents[3] / "skills"


def _is_runtime_cache(path: Path, skill_dir: Path) -> bool:
    """Python/tool caches; sibling bytecode only beside its source (a lone .pyc may be shipped)."""
    relative = path.relative_to(skill_dir)
    if any(part in _RUNTIME_CACHE_DIRS for part in relative.parts[:-1]):
        return True
    if path.name in _RUNTIME_CACHE_DIRS and path.is_dir():
        return True
    return path.suffix in {".pyc", ".pyo"} and path.with_suffix(".py").is_file()


def _ignore_runtime_cache(directory: str, names: list[str]) -> list[str]:
    root = Path(directory)
    return [name for name in names if _is_runtime_cache(root / name, root)]


def _package_files(directory: Path, include_runtime_cache: bool) -> list[tuple[tuple[str, ...], str]]:
    """``(relative parts, path)`` of every file, in the order ``sorted(directory.rglob("*"))`` gives
    (pathlib orders by components; symlinked dirs are listed, not entered). Strings, not Paths:
    this runs over the whole bundle on every sync."""
    found = []
    for here, _dirs, files in os.walk(directory):
        rel = os.path.relpath(here, directory)
        parts = () if rel == "." else tuple(rel.split(os.sep))
        cached = any(p in _RUNTIME_CACHE_DIRS for p in parts)
        for name in files:
            full = os.path.join(here, name)
            if not os.path.isfile(full):
                continue
            if not include_runtime_cache and (cached or (
                    name.endswith((".pyc", ".pyo")) and os.path.isfile(full[:-4] + ".py"))):
                continue
            found.append(((*parts, name), full))
    found.sort(key=lambda item: item[0])
    return found


def dir_hash(directory: Path, *, include_runtime_cache: bool = False) -> str:
    """MD5 over each file's relative path and bytes, in sorted order: the manifest's hash."""
    hasher = hashlib.md5(usedforsecurity=False)
    with suppress(OSError):
        for parts, full in _package_files(directory, include_runtime_cache):
            hasher.update(os.sep.join(parts).encode("utf-8"))
            with open(full, "rb") as f:
                hasher.update(f.read())
    return hasher.hexdigest()


def _matches_origin(directory: Path, origin: str, user_hash: str | None = None) -> bool:
    """Unchanged ownership against a clean OR an exact pre-filter (cache-included) hash."""
    if not origin:
        return False
    current = dir_hash(directory) if user_hash is None else user_hash
    return current == origin or dir_hash(directory, include_runtime_cache=True) == origin


def read_manifest_file(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return {}
    result = {}
    for line in filter(None, (ln.strip() for ln in text.splitlines())):
        name, sep, hash_val = line.partition(":")
        result[name.strip() if sep else line] = hash_val.strip() if sep else ""
    return result


def manifest_text(entries: Mapping[str, str]) -> str:
    return "".join(f"{n}:{h}\n" for n, h in sorted(entries.items()))


def _lines(path: Path) -> set[str]:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return set()
    return {s for s in (ln.strip() for ln in text.splitlines()) if s and not s.startswith("#")}


def _skill_mds(root: Path, *, relative: bool = False) -> list[Path]:
    if not root.exists():
        return []
    return [md for md in root.rglob("SKILL.md")
            if not (is_excluded_path(md.relative_to(root), root=root) if relative else is_excluded_path(md))]


@dataclass(frozen=True, slots=True)
class SyncResult:
    copied: tuple[str, ...] = ()
    updated: tuple[str, ...] = ()
    skipped: int = 0
    user_modified: tuple[str, ...] = ()
    cleaned: tuple[str, ...] = ()
    suppressed: tuple[str, ...] = ()
    relocated: tuple[str, ...] = ()
    shadowed_by_external: tuple[str, ...] = ()
    total_bundled: int = 0
    essential_only: bool = False
    messages: tuple[str, ...] = ()          # what the old sync printed when not quiet


@dataclass(slots=True)
class _Run:
    """One sync's working state; never outlives `ensure_bundled`."""

    skills: Path
    bundled: Path
    manifest: dict[str, str]
    skipped: int = 0
    out: dict[str, list[str]] = field(default_factory=lambda: {k: [] for k in (
        "copied", "updated", "user_modified", "suppressed", "relocated", "shadowed_by_external", "messages")})
    active_index: dict[str, list[Path]] | None = None
    hub_paths: set[str] = field(default_factory=set)

    def say(self, msg: str) -> None:
        self.out["messages"].append(msg)

    def rel(self, path: Path) -> str:
        return path.relative_to(self.skills).as_posix()

    def rmtree(self, path: Path) -> None:
        """rmtree that makes read-only entries (Nix/deb copies) writable, refusing anything that is
        not strictly inside the skills root."""
        target, root = Path(path).resolve(), self.skills.resolve()
        if root not in target.parents:
            raise ValueError(f"refusing to rmtree {target!r}: not strictly under {root!r}")

        def on_error(func, fpath, _exc):
            for p in (os.path.dirname(fpath), fpath):
                with suppress(OSError):
                    os.chmod(p, stat.S_IRWXU)
            func(fpath)
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=on_error)
        else:
            shutil.rmtree(path, onerror=on_error)


def _hub_paths(skills: Path) -> set[str]:
    try:
        data = json.loads((skills / ".hub" / "lock.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return set()
    installed = data.get("installed") if isinstance(data, dict) else None
    entries = [e for e in (installed or {}).values() if isinstance(e, dict)] if isinstance(installed, dict) else []
    return {str(e["install_path"]).strip("/") for e in entries if e.get("install_path")}


def _recover_renamed(run: _Run, name: str, dest: Path) -> str | None:
    """Move a stale copy to its new path after an upstream rename or recategorization (else it reads
    as user-deleted forever). Only a copy that still hashes to the origin, proof we placed it, moves."""
    origin = run.manifest.get(name, "")
    if not origin:
        return None
    if run.active_index is None:
        run.active_index = {}
        for md in _skill_mds(run.skills):
            run.active_index.setdefault(skill_name_of(md, md.parent.name), []).append(md.parent)
        run.hub_paths = _hub_paths(run.skills)
    for candidate in run.active_index.get(name, []):
        if candidate == dest or not candidate.is_dir():
            continue
        try:
            rel = run.rel(candidate)
        except ValueError:
            continue
        if rel in run.hub_paths:
            continue
        if not _matches_origin(candidate, origin):
            run.say(f"  ⚠ {name}: upstream moved this skill to {run.rel(dest)}, but your modified copy at {rel} "
                    f"was kept — it will not receive updates. Run `hermes skills reset {name} --restore` to "
                    "move to the new location.")
            continue
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(candidate), str(dest))
        except OSError:
            logger.warning("Could not relocate renamed skill %s -> %s", candidate, dest, exc_info=True)
            return None
        run.say(f"  → {name} (moved {rel} → {run.rel(dest)})")
        return rel
    return None


def _defer_to_external(run: _Run, name: str, dest: Path, bundled_hash: str) -> None:
    """An external_dirs source provides this skill: a local copy would collide. Remove a stale local
    shadow from an earlier sync only when it is byte-identical (a user's own skill differs)."""
    run.out["shadowed_by_external"].append(name)
    run.skipped += 1
    run.say(f"  ⇢ {name} (deferred to external_dirs, not written to local tree)")
    if dest.exists() and dir_hash(dest) == bundled_hash:
        run.rmtree(dest)
        run.say(f"  ✓ removed stale shadow of {name}")
        run.manifest.pop(name, None)


def _install_new(run: _Run, name: str, src: Path, dest: Path, bundled_hash: str) -> None:
    try:
        if dest.exists():
            # Never overwrite a same-named user skill; baseline only a byte-identical copy.
            run.skipped += 1
            if dir_hash(dest) == bundled_hash:
                run.manifest[name] = bundled_hash
            else:
                run.say(f"  ⚠ {name}: bundled version shipped but you already have a local skill by this name "
                        f"— yours was kept. Run `hermes skills reset {name}` to replace it with the bundled version.")
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dest, ignore=_ignore_runtime_cache)
        run.out["copied"].append(name)
        run.manifest[name] = bundled_hash
        run.say(f"  + {name}")
    except OSError as e:
        run.say(f"  ! Failed to copy {name}: {e}")  # not recorded: the next sync retries


def _replace_dir(run: _Run, src: Path, dest: Path) -> None:
    """Swap in a fresh copy through a .bak sibling, restoring it when the copy fails."""
    backup = dest.with_suffix(".bak")
    if backup.exists():  # a stale .bak would make move() nest dest inside it
        run.rmtree(backup)
    shutil.move(str(dest), str(backup))
    try:
        shutil.copytree(src, dest, ignore=_ignore_runtime_cache)
    except OSError:
        if dest.exists():
            with suppress(OSError):
                run.rmtree(dest)
        if not dest.exists():
            shutil.move(str(backup), str(dest))
        raise
    with suppress(OSError):
        run.rmtree(backup)


def _update_existing(run: _Run, name: str, src: Path, dest: Path, bundled_hash: str) -> None:
    origin = run.manifest.get(name, "")
    if origin and bundled_hash == origin:  # bundled unchanged: skip without hashing the user copy
        run.skipped += 1
        return
    user_hash = dir_hash(dest)
    if not origin:  # v1 migration: baseline from the user's copy
        run.manifest[name] = user_hash
        run.skipped += 1
        return
    if not _matches_origin(dest, origin, user_hash):
        run.out["user_modified"].append(name)
        run.say(f"  ~ {name} (user-modified, skipping)")
        return
    try:
        _replace_dir(run, src, dest)
    except OSError as e:
        run.say(f"  ! Failed to update {name}: {e}")
        return
    run.manifest[name] = bundled_hash
    run.out["updated"].append(name)
    run.say(f"  ↑ {name} (updated)")


def _sync_one(run: _Run, name: str, src: Path, external: set[str]) -> None:
    dest = run.skills / src.relative_to(run.bundled)
    bundled_hash = dir_hash(src)
    orphan = dest.with_suffix(".bak")  # an interrupted update left the only copy there
    if orphan.exists() and not dest.exists():
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(orphan), str(dest))
        except OSError:
            logger.warning("Could not recover orphaned skill backup %s", orphan, exc_info=True)
    if not dest.exists() and name in run.manifest and _recover_renamed(run, name, dest):
        run.out["relocated"].append(name)
    if name in external:
        _defer_to_external(run, name, dest, bundled_hash)
    elif name not in run.manifest:
        _install_new(run, name, src, dest, bundled_hash)
    elif dest.exists():
        _update_existing(run, name, src, dest, bundled_hash)
    else:
        run.skipped += 1  # recorded but gone: the user deleted it


def _clean_removed(run: _Run, bundled_names: set[str]) -> list[str]:
    """Drop entries for skills that left the bundle once no copy is left: an entry is a still-present
    copy's only built-in provenance record."""
    removed = sorted(set(run.manifest) - bundled_names)
    if not removed:
        return []
    archive = run.skills / ".archive"
    present = {skill_name_of(md, md.parent.name) for md in _skill_mds(run.skills)} | (
        {p.name for p in archive.iterdir() if p.is_dir()} if archive.is_dir() else set())
    cleaned = [name for name in removed if name not in present]
    for name in cleaned:
        del run.manifest[name]
    return cleaned


def _seed_descriptions(run: _Run, only_dirs: set[Path] | None) -> None:
    for desc in run.bundled.rglob("DESCRIPTION.md"):
        target = run.skills / desc.relative_to(run.bundled)
        if (only_dirs is not None and target.parent not in only_dirs) or target.exists():
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(desc, target)
        except OSError as e:
            logger.debug("Could not copy %s: %s", desc, e)


def _external_names(settings: SkillSettings | None) -> set[str]:
    names: set[str] = set()
    for ext in settings.external_dirs if settings else ():
        for md in _skill_mds(ext):
            names.update({md.parent.name, skill_name_of(md, "")})
    names.discard("")
    return names


def ensure_bundled(home: Home, *, bundled_dir: Path | None = None, config: Config | None = None,
                   environ: Mapping[str, str] | None = None) -> SyncResult:
    """Sync *bundled_dir* (default `bundled_skills_dir(environ)`) into ``<home>/skills``. *config* is
    needed only for ``skills.external_dirs`` (a skill an external dir provides is never copied)."""
    environ = {} if environ is None else environ
    bundled = bundled_dir if bundled_dir is not None else bundled_skills_dir(environ)
    essential_only = (Path(home.path) / NO_BUNDLED_SKILLS_MARKER).exists()
    if not bundled.exists():
        return SyncResult(essential_only=essential_only)
    skills = Path(home.path) / "skills"
    skills.mkdir(mode=0o700, parents=True, exist_ok=True)
    found = [(skill_name_of(md, md.parent.name), md.parent) for md in _skill_mds(bundled, relative=True)]
    if essential_only:
        found = [(n, s) for n, s in found if n in ESSENTIAL_SKILLS]
    suppressed = _lines(skills / ".curator_suppressed")
    settings = SkillSettings.parse(home, config, environ) if config is not None else None
    external = _external_names(settings)
    manifest_path = skills / MANIFEST
    run = _Run(skills, bundled, read_manifest_file(manifest_path))
    before = manifest_text(run.manifest) if manifest_path.exists() else None
    for name, src in found:
        if name in suppressed and name not in ESSENTIAL_SKILLS:  # curator-pruned built-ins stay pruned
            run.out["suppressed"].append(name)
            continue
        _sync_one(run, name, src, external)
    # Opted out: `found` is only the essential set, so cleaning would drop tracking for the rest.
    cleaned = [] if essential_only else _clean_removed(run, {n for n, _ in found})
    _seed_descriptions(run, {(skills / s.relative_to(bundled)).parent for _, s in found} if essential_only else None)
    if manifest_text(run.manifest) != before:
        atomic_write(manifest_path, manifest_text(run.manifest))
    out = {k: tuple(v) for k, v in run.out.items()}
    return SyncResult(skipped=run.skipped, cleaned=tuple(cleaned), total_bundled=len(found),
                      essential_only=essential_only, **out)


def bundled_by_name(bundled: Path) -> dict[str, Path]:
    """Each bundled skill's name and its stock directory (the last one of a repeated name wins)."""
    return {skill_name_of(md, md.parent.name): md.parent for md in _skill_mds(bundled, relative=True)}


def modified_bundled(skills: Path, bundled: Path) -> list[tuple[str, Path, Path]]:
    """Bundled skills whose copy under *skills* no longer hashes to the origin the manifest recorded
    (the ones a sync keeps as user-modified): (name, the user's copy, the stock copy), by name."""
    manifest = read_manifest_file(skills / MANIFEST)
    if not manifest:
        return []
    found = []
    for md in _skill_mds(bundled, relative=True):
        name, stock = skill_name_of(md, md.parent.name), md.parent
        mine = skills / stock.relative_to(bundled)
        if manifest.get(name) and mine.exists() and not _matches_origin(mine, manifest[name]):
            found.append((name, mine, stock))
    return sorted(found, key=lambda entry: entry[0])


def package_files(directory: Path) -> list[str]:
    """The files of a skill package as posix paths relative to it, runtime caches left out."""
    return sorted("/".join(parts) for parts, _ in _package_files(directory, False))
