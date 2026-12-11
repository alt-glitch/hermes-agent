"""`hermes skills check [NAME]`: whether each hub-installed skill (`skills/.hub/lock.json`) still
matches its source.

An entry is `invalid_install` when its recorded path is unsafe (absolute, `..`, a symlink on the
way, not ending in the skill's name), `orphaned` when that directory is gone. An `official` skill is
compared with this checkout's `optional-skills/` copy: the hash of its files against the
`content_hash` recorded at install, `up_to_date` or `update_available`.

This build does not reach the hub registries. A skill whose source is a registry (skills.sh, GitHub,
ClawHub, a URL), an official catalog stub whose content lives in another repository, or an official
skill this checkout does not ship is `unavailable`: main's word for a source it could not fetch.
Nothing is written (main writes nothing either: no `.hub`, no cache, no lock).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from hermes.cli.context import Context
    from hermes.cli.table.skills import SkillsCheck

ORPHANED_NOTE = ("— lock-file entries whose local directory is missing or replaced by a non-directory. For "
                 "missing directories, remove the stale entry with: hermes skills uninstall <name>\n")


@dataclass(frozen=True, slots=True)
class Checked:
    name: str
    source: str
    status: str  # invalid_install | orphaned | unavailable | up_to_date | update_available


def check(ctx: Context[SkillsCheck]) -> int:
    from hermes.cli.commands._skills_table import console_width, table, wrap

    width = console_width(ctx.environ)
    results = checked(ctx.home.path / "skills", optional_skills_dir(ctx.environ), ctx.args.name)
    if not results:
        for line in wrap("No hub-installed skills to check.\n", width):
            print(line)
        return 0
    for line in table("Skill Updates", ("Name", "Source", "Status"), [[r.name, r.source, r.status] for r in results],
                      width):
        print(line)
    updates = sum(r.status == "update_available" for r in results)
    lines = [f"{updates} update(s) available across {len(results)} checked skill(s)\n"]
    if orphaned := [r.name for r in results if r.status == "orphaned"]:
        lines.append(f"Orphaned: {', '.join(orphaned)} {ORPHANED_NOTE}")
    for text in lines:
        for line in wrap(text, width):
            print(line)
    return 0


def optional_skills_dir(environ: Mapping[str, str]) -> Path:
    """`HERMES_OPTIONAL_SKILLS` (package-manager wrappers), else the checkout's `optional-skills/`."""
    override = environ.get("HERMES_OPTIONAL_SKILLS", "").strip()
    return Path(override) if override else Path(__file__).resolve().parents[4] / "optional-skills"


def checked(skills: Path, optional: Path, only: str | None = None) -> list[Checked]:
    out = []
    for name, entry in _installed(skills / ".hub" / "lock.json"):
        if only and name != only:
            continue
        source = str(entry.get("source", ""))
        try:
            folder = _install_dir(skills, entry.get("install_path", ""), name)
        except (ValueError, OSError, RuntimeError):
            out.append(Checked(name, source, "invalid_install"))
            continue
        if not folder.is_dir():
            out.append(Checked(name, source, "orphaned"))
            continue
        latest = _official_hash(optional, str(entry.get("identifier", ""))) if source == "official" else None
        if latest is None:
            out.append(Checked(name, source, "unavailable"))
        else:
            same = entry.get("content_hash", "") == latest
            out.append(Checked(name, source, "up_to_date" if same else "update_available"))
    return out


def _installed(lock: Path) -> list[tuple[str, Mapping[str, Any]]]:
    try:
        data = json.loads(lock.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    found = data.get("installed") if isinstance(data, dict) else None
    return [(str(k), v) for k, v in found.items() if isinstance(v, dict)] if isinstance(found, dict) else []


def _clean(value: object, *, nested: bool) -> str:
    """A relative, traversal-free POSIX path with no drive or stream colon, else ValueError."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("empty path")
    text = value.strip().replace("\\", "/")
    parts = [p for p in PurePosixPath(text).parts if p not in ("", ".")]
    if text.startswith("/") or not parts or ".." in parts or any(":" in p for p in parts) or (
            not nested and len(parts) != 1):
        raise ValueError(f"unsafe path: {value}")
    return "/".join(parts)


def _install_dir(skills: Path, install_path: object, name: str) -> Path:
    """The skill's directory under *skills*, refusing a path that leaves it, names the root itself,
    ends in another name, or passes through a symlink (which `resolve` would follow)."""
    relative = _clean(install_path, nested=True)
    if relative.split("/")[-1] != _clean(name, nested=False):
        raise ValueError(f"unsafe install path: {install_path}")
    root, target = skills.resolve(), skills
    for part in relative.split("/"):
        target = target / part
        if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
            raise ValueError(f"unsafe install path: {install_path}")
    target = target.resolve()
    if target == root or not target.is_relative_to(root):
        raise ValueError(f"unsafe install path: {install_path}")
    return target


def _official_hash(optional: Path, identifier: str) -> str | None:
    """The hash of the official skill *identifier* as this checkout ships it; None when it is not
    here or is a stub for content kept in another repository."""
    relative = identifier.split("/", 1)[-1] if identifier.startswith("official/") else identifier
    try:
        root = optional.resolve()
        wanted = (optional / relative).resolve()
    except (OSError, ValueError):
        return None
    if not wanted.is_relative_to(root):
        return None
    folder = wanted if wanted.is_dir() else _by_name(optional, relative.rsplit("/", 1)[-1])
    if folder is None or _points_upstream(folder / "SKILL.md"):
        return None
    files = {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file() and not _skipped(
        p.relative_to(folder).as_posix())}
    return _bundle_hash(files) if files else None


def _skipped(relative: str) -> bool:
    """Dotfiles, bytecode and `__pycache__` never ship in a bundle."""
    base = relative.rsplit("/", 1)[-1]
    return base.startswith(".") or base.endswith(".pyc") or "__pycache__" in relative.split("/")


def _bundle_hash(files: Mapping[str, Path]) -> str:
    """main's install-time `content_hash`: each path, a NUL, its bytes, in path order."""
    digest = hashlib.sha256()
    for relative in sorted(files):
        try:
            data = files[relative].read_bytes()
        except OSError:
            continue
        digest.update(relative.encode("utf-8") + b"\x00" + data)
    return f"sha256:{digest.hexdigest()[:16]}"


def _by_name(optional: Path, name: str) -> Path | None:
    return next((md.parent for md in _skill_files(optional) if md.parent.name == name), None)


def _skill_files(optional: Path) -> Iterator[Path]:
    from hermes.tools.skills import EXCLUDED_DIRS, SUPPORT_DIRS

    if not optional.is_dir():
        return
    for md in sorted(optional.rglob("SKILL.md")):
        parts = md.relative_to(optional).parts
        if any(p in EXCLUDED_DIRS for p in parts) or any(
                p in SUPPORT_DIRS and (optional.joinpath(*parts[:i]) / "SKILL.md").exists()
                for i, p in enumerate(parts[:-1]) if i > 0):
            continue
        yield md


def _points_upstream(skill_md: Path) -> bool:
    """`metadata.hermes.upstream: {repo: owner/name, path: ...}`: a catalog stub for content kept in
    another repository."""
    from hermes.tools.skills._manifest import Manifest, read_manifest

    manifest = read_manifest(skill_md, lenient=True) if skill_md.is_file() else None
    upstream = manifest.hermes.get("upstream") if isinstance(manifest, Manifest) else None
    if not isinstance(upstream, dict):
        return False
    repo = str(upstream.get("repo", "")).strip().strip("/")
    path = [p for p in str(upstream.get("path", "")).strip().strip("/").split("/") if p not in ("", ".")]
    return bool(repo) and repo.count("/") == 1 and bool(path) and ".." not in path

