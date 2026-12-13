"""The machine's model files: `<root>/models/*.gguf`, companions in `models/assets/`.

Models are a machine asset, shared by every profile and by `main` (the same directories it uses). A
split GGUF is one model, listed once by its first part and only when every part is on disk, so a
download in progress never reads as a model. Discovery is a snapshot: a file can vanish or a link can
dangle between listing and sizing, and that row is skipped, never an error.
"""

import contextlib
import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from hermes.model.local.catalog import Catalog, LocalModelId, model_id_from_stem

log = logging.getLogger(__name__)

SPLIT_PART: Final = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$")
PARTIAL_DIR: Final = ".downloads"


@dataclass(frozen=True, slots=True)
class StagedModel:
    id: LocalModelId
    size_bytes: int


class Library:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.models = root / "models"
        self.assets = self.models / "assets"
        self.partials = self.models / PARTIAL_DIR

    def staged_files(self) -> list[Path]:
        """Servable GGUFs: single files, and complete splits by their first part."""
        try:
            files = sorted(p for p in self.models.glob("*.gguf") if p.is_file())
        except OSError:
            return []
        names = {p.name for p in files}
        out = []
        for path in files:
            match = SPLIT_PART.search(path.name)
            if match is None:
                out.append(path)
            elif match.group(1) == "00001":
                stem, count = path.name[: match.start()], match.group(2)
                if all(f"{stem}-{i:05d}-of-{count}.gguf" in names for i in range(2, int(count) + 1)):
                    out.append(path)
        return out

    def staged_ids(self) -> list[LocalModelId]:
        return [model_id_from_stem(p.stem) for p in self.staged_files()]

    def staged(self) -> list[StagedModel]:
        rows = []
        for path in self.staged_files():
            size = self._size(path)
            if size is not None:
                rows.append(StagedModel(model_id_from_stem(path.stem), size))
        return rows

    def _size(self, first: Path) -> int | None:
        """Every part of a split counts: its first file can be a metadata stub of a few MB."""
        match = SPLIT_PART.search(first.name)
        parts = [first]
        if match is not None:
            stem, count = first.name[: match.start()], int(match.group(2))
            parts = [first.with_name(f"{stem}-{i:05d}-of-{count:05d}.gguf") for i in range(1, count + 1)]
        try:
            return sum(p.stat().st_size for p in parts)
        except OSError as error:
            log.warning("local model unavailable: %s: %s", first, error)
            return None

    def files_of(self, model_id: LocalModelId, catalog: Catalog) -> list[Path]:
        """Every local file of a model: its parts and the catalog companions present on disk."""
        files = [p for p in self.models.glob("*.gguf") if model_id_from_stem(p.stem) == model_id]
        owner = catalog.owner_of(model_id)
        if owner is not None:
            for extra in owner[0].extras:
                if (self.assets / extra.asset.local_name).exists():
                    files.append(self.assets / extra.asset.local_name)
        return files

    def delete(self, model_id: LocalModelId, catalog: Catalog) -> bool:
        files = self.files_of(model_id, catalog)
        for path in files:
            path.unlink(missing_ok=True)
        return bool(files)

    def sideload(self, source: Path) -> tuple[LocalModelId, bool]:
        """Register a GGUF already on this machine: a hard link, else a symlink, else a copy. The original
        stays where it is; deleting the model from Hermes removes only ours. (id, already present)."""
        target = self.models / source.name
        if target.exists() or target.is_symlink():
            return LocalModelId(target.stem), True
        self.models.mkdir(parents=True, exist_ok=True)
        link = getattr(os, "link", None)
        try:
            if link is None:
                raise OSError("no hard links here")
            link(source, target)
        except OSError:
            try:
                target.symlink_to(source)
            except OSError:
                shutil.copyfile(source, target)
        return LocalModelId(target.stem), False

    def adopt_legacy(self) -> list[Path]:
        """Move models left in the old per-profile layout (`profiles/<name>/models`) into the machine
        directory. A rename only: a profile on another volume is left in place rather than copied."""
        profiles = self.root / "profiles"
        moved: list[Path] = []
        try:
            homes = sorted(p for p in profiles.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            return moved
        for home in homes:
            old = home / "models"
            if not old.is_dir():
                continue
            for source_dir, target_dir in ((old, self.models), (old / "assets", self.assets)):
                for source in sorted(source_dir.glob("*.gguf")):
                    target = target_dir / source.name
                    if target.exists():
                        log.warning("legacy model %s not moved: %s already exists", source, target)
                        continue
                    try:
                        target_dir.mkdir(parents=True, exist_ok=True)
                        os.rename(source, target)
                    except FileNotFoundError:
                        continue
                    except OSError as error:
                        log.warning("legacy model %s not moved: %s", source, error)
                        continue
                    moved.append(target)
            for emptied in (old / "assets", old):
                with contextlib.suppress(OSError):
                    emptied.rmdir()
        return moved
