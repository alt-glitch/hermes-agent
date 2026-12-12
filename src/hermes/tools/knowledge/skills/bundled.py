"""Explicit maintenance of one profile's built-in skills.

Automatic seeding is controlled separately from removing existing copies. Removal rechecks each
approved candidate against the manifest and leaves edited, Hub, external and local packages alone.
"""

import os
import shutil
import tempfile
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from hermes.core.fs import FileLock, atomic_write
from hermes.core.home import Home
from hermes.tools.knowledge.skills import edits, hub, manage, records, sync
from hermes.tools.knowledge.skills.catalog import SkillEntry, load_catalog
from hermes.tools.knowledge.skills.hub_sources import contained
from hermes.tools.knowledge.skills.manifest import skill_name_of
from hermes.tools.knowledge.skills.settings import SkillSettings

_MARKER = ("This profile opted out of bundled-skill seeding (`hermes {command}`).\n"
           "Delete this file to re-enable sync on the next `hermes update`.\n")


def set_opt_out(home: Home, enabled: bool, *, on_create: bool = False) -> Path:
    marker = contained(home.path, sync.NO_BUNDLED_SKILLS_MARKER)
    if enabled:
        marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(marker, _MARKER.format(command="profile create --no-skills" if on_create else "skills opt-out"))
    else:
        marker.unlink(missing_ok=True)
    return marker


@dataclass(frozen=True, slots=True)
class Bundled:
    home: Home
    settings: SkillSettings
    bundle: Path
    sources: Mapping[str, Path]

    @classmethod
    def read(cls, home: Home, settings: SkillSettings, env: Mapping[str, str]) -> Bundled:
        bundle = sync.bundled_skills_dir(env)
        return cls(home, settings, bundle, sync.bundled_by_name(bundle))

    @property
    def local(self) -> Path:
        return self.settings.local

    def _target(self, source: Path) -> Path:
        return contained(self.local, source.relative_to(self.bundle).as_posix())

    @contextmanager
    def _locked(self, names: Sequence[str]) -> Generator[dict[str, str]]:
        self.local.mkdir(mode=0o700, parents=True, exist_ok=True)
        skills = edits.Skills(self.settings, self.home.root, self.home.profile.name, scan=False)
        manifest = contained(self.local, sync.MANIFEST)
        with (FileLock.beside(manifest, timeout=120), manage._locked(skills, names, targets_too=False)):
            yield sync.read_manifest_file(manifest)

    def _save(self, manifest: Mapping[str, str]) -> None:
        atomic_write(self.local / sync.MANIFEST, sync.manifest_text(manifest))

    def pristine(self) -> list[str]:
        managed = hub.installed(self.local)
        eligible = []
        for name, digest in sorted(sync.read_manifest_file(self.local / sync.MANIFEST).items()):
            if name not in self.sources or name in managed:
                continue
            try:
                target = self._target(self.sources[name])
            except ValueError:
                continue
            if target.is_dir() and sync._hashes_to(target, digest):
                eligible.append(name)
        return eligible

    def remove(self, approved: Sequence[str]) -> list[str]:
        """Only the intersection of the preview and the still-pristine set may be removed."""
        with self._locked(approved) as manifest:
            names = sorted(set(approved).intersection(self.pristine()))
            removed = []
            for name in names:
                target = self._target(self.sources[name])
                if not sync._hashes_to(target, manifest[name]):
                    continue
                with tempfile.TemporaryDirectory(dir=self.local / ".locks") as staging:
                    backup = Path(staging) / "old"
                    target.rename(backup)
                    try:
                        del manifest[name]
                        self._save(manifest)
                    except BaseException:
                        backup.rename(target)
                        raise
                removed.append(name)
            return removed

    def match(self, identifier: str) -> str | None:
        """Recognize the same built-in when passed the Skills Hub site's install link."""
        key = identifier.strip().strip("/")
        if "/" in key and not key.lower().startswith(("nousresearch/hermes-agent/skills/",
                                                      "skills-sh/nousresearch/hermes-agent/")):
            return None
        name = key.rsplit("/", 1)[-1]
        return name if name in self.sources else None

    def reset(self, name: str) -> None:
        """Forget ownership of the local copy. Further syncs leave user edits in place."""
        with self._locked([name]) as manifest:
            if name not in self.sources and name not in manifest:
                raise ValueError(f"{name!r} is not a tracked bundled skill.")
            if name in manifest:
                del manifest[name]
                self._save(manifest)

    def restore(self, name: str, *, replace: bool) -> Path:
        """An explicit reset may replace edits. An install only fills missing files."""
        if name not in self.sources:
            raise ValueError(f"{name!r} has no bundled source.")
        with self._locked([name]) as manifest:
            source = self.sources[name]
            target = self._target(source)
            if name in hub.installed(self.local):
                raise ValueError(f"A Hub skill owns {name!r}. Uninstall the Hub copy before restoring this one.")
            if not replace and (active := load_catalog(self.settings).lookup(name)) is not None:
                if isinstance(active, SkillEntry):
                    return active.skill_dir
                raise ValueError(f"Several skills answer to {name!r}.")
            md = contained(target, "SKILL.md")
            if md.exists() and (not replace or skill_name_of(md, target.name) != name):
                raise ValueError("A different skill already owns this directory.")
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and not replace:
                for item in target.rglob("*"):
                    contained(target, item.relative_to(target).as_posix())
                shutil.copytree(source, target, dirs_exist_ok=True, ignore=sync._skip_caches,
                                copy_function=_copy_missing)
            elif target.exists():
                if not md.is_file():
                    raise ValueError(f"{target} no longer contains the bundled skill.")
                with tempfile.TemporaryDirectory(dir=self.local / ".locks") as staging:
                    staged = Path(staging) / "next"
                    backup = Path(staging) / "old"
                    shutil.copytree(source, staged, ignore=sync._skip_caches)
                    target.rename(backup)
                    try:
                        staged.rename(target)
                    except BaseException:
                        backup.rename(target)
                        raise
            else:
                shutil.copytree(source, target, ignore=sync._skip_caches)
            manifest[name] = sync.tree_hash(source)
            self._save(manifest)
            _activate(self.local, name)
            return target


def _copy_missing(source: str, destination: str) -> str:
    return destination if os.path.lexists(destination) else shutil.copy2(source, destination)


def _activate(local: Path, name: str) -> None:
    path = contained(local, ".curator_suppressed")
    if path.exists():
        with FileLock.beside(path):
            previous = path.read_text(encoding="utf-8-sig").splitlines(keepends=True)
            kept = [line for line in previous if line.strip() != name]
            if previous != kept:
                atomic_write(path, "".join(kept))
    records._mutate(local, name, lambda rec, _: rec.update(state="active", archived_at=None))
