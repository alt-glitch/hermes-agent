"""Profile-owned Petdex installation, shared by Desktop and the command line.

A local pet is one directory with a pet.json and a PNG or WebP atlas. Nothing from that
directory is executed, and a declared sprite path cannot point outside it.
"""

import io
import json
import math
import re
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core import fs
from hermes.core.config.store import ConfigStore
from hermes.core.json import JsonObject

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document

MAX_BYTES = 20 * 1024 * 1024
_LIMIT_METADATA = 128 * 1024
_SHEET_NAMES = ("spritesheet.webp", "spritesheet.png", "sprite.webp", "sprite.png")


class PetError(ValueError):
    """Invalid installation or gallery response."""


@dataclass(frozen=True, slots=True)
class Pet:
    slug: str
    name: str
    sheet: Path

    def read_sheet(self) -> bytes:
        with self.sheet.open("rb") as stream:
            content = stream.read(MAX_BYTES + 1)
        _format(content)
        return content

    def archive(self) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            metadata = _metadata(self.sheet.parent)
            metadata.update(id=self.slug, displayName=self.name, spritesheetPath=self.sheet.name)
            archive.writestr(f"{self.slug}/pet.json", json.dumps(metadata, ensure_ascii=False))
            archive.writestr(f"{self.slug}/{self.sheet.name}", self.read_sheet())
        return output.getvalue()


def _format(data: bytes) -> str:
    from PIL import Image

    if len(data) > MAX_BYTES:
        raise PetError("Pet sprite is too large.")
    try:
        with Image.open(io.BytesIO(data), formats=["WEBP", "PNG"]) as image:
            if image.width > 4096 or image.height > 4096 or image.width < 192 or image.height < 208:
                raise PetError("Unsupported pet sprite dimensions.")
            image.verify()
            return "webp" if image.format == "WEBP" else "png"
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise PetError("Invalid PNG or WebP pet sprite.") from None


def valid_name(name: str) -> bool:
    return bool(name and not name.startswith(".") and not re.search(r"[\\/:\x00-\x1f\x7f]", name))


def _metadata(folder: Path) -> JsonObject:
    path = folder / "pet.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _LIMIT_METADATA:
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def display_name(raw: object, default: str) -> str:
    return "".join(c for c in str(raw or default) if c.isprintable()).strip() or default


def scale(value: str | float) -> float:
    factor = float(value)
    if not math.isfinite(factor):
        raise PetError("Enter a finite size.")
    return max(0.1, min(3.0, factor))


class Pets:
    def __init__(self, home: Path) -> None:
        self.root = home / "pets"
        self.config = ConfigStore(home)
        self.lock = fs.FileLock(home / ".pets.lock")

    def _folder(self, slug: str) -> Path:
        if not valid_name(slug) or (self.root / slug).is_symlink() or self.root.is_symlink():
            raise PetError("Use an installed pet name.")
        return self.root / slug

    def load(self, slug: str) -> Pet | None:
        folder = self._folder(slug)
        if not folder.is_dir():
            return None
        metadata = _metadata(folder)
        names = (str(metadata.get("spritesheetPath") or ""), *_SHEET_NAMES)
        for name in names:
            sheet = folder / name
            if (valid_name(name) and sheet.suffix.lower() in (".png", ".webp")
                    and not sheet.is_symlink() and sheet.is_file()):
                return Pet(slug, display_name(metadata.get("displayName"), slug), sheet)
        return None

    def installed(self) -> tuple[Pet, ...]:
        if not self.root.is_dir() or self.root.is_symlink():
            return ()
        return tuple(pet for child in sorted(self.root.iterdir())
                     if valid_name(child.name) and not child.is_symlink() and (pet := self.load(child.name)))

    def settings(self) -> dict[str, Any]:
        raw = self.config.document().get(("display", "pet"))
        return raw if isinstance(raw, dict) else {}

    def _update(self, previous: str | None = None, **changes: object) -> None:
        def apply(doc: Document) -> None:
            if previous is not None and doc.get(("display", "pet", "slug")) != previous:
                return
            for key, value in changes.items():
                doc.set(("display", "pet", key), value)

        self.config.update(apply)

    def select(self, slug: str) -> Pet:
        with self.lock:
            pet = self.load(slug)
            if not pet:
                raise PetError(f"'{slug}' is not installed")
            pet.read_sheet()
            self._update(slug=slug, enabled=True)
            return pet

    def install(self, slug: str, name: str, content: bytes, *, force: bool = False) -> Pet:
        folder = self._folder(slug)
        filename = "spritesheet." + _format(content)
        with self.lock:
            if not force and (present := self.load(slug)):
                return present
            folder.mkdir(parents=True, exist_ok=True)
            if (folder / filename).is_symlink() or (folder / "pet.json").is_symlink():
                raise PetError("Invalid installation path.")
            fs.atomic_write(folder / filename, content)
            fs.write_json(folder / "pet.json", {"id": slug, "displayName": name, "spritesheetPath": filename})
        return Pet(slug, name, folder / filename)

    def remove(self, slug: str) -> None:
        with self.lock:
            pet = self.load(slug)
            if not pet:
                raise PetError(f"'{slug}' is not installed")
            self._update(slug, slug="", enabled=False)
            shutil.rmtree(pet.sheet.parent)

    def rename(self, slug: str, name: str) -> Pet:
        if not name.strip() or not name.isprintable():
            raise PetError("Enter a display name.")
        with self.lock:
            pet = self.load(slug)
            if not pet:
                raise PetError(f"'{slug}' is not installed")
            stem = re.sub("[^a-z0-9]+", "-", name.strip().lower()).strip("-") or "pet"
            new, count = stem, 1
            while new != slug and self._folder(new).exists():
                count += 1
                new = f"{stem}-{count}"
            folder = pet.sheet.parent
            if (folder / "pet.json").is_symlink():
                raise PetError("Invalid pet metadata.")
            original = _metadata(folder)
            dest = self._folder(new)
            if new != slug:
                folder.rename(dest)
            try:
                metadata = {**original, "id": new, "displayName": name.strip(), "spritesheetPath": pet.sheet.name}
                fs.write_json(dest / "pet.json", metadata)
                if new != slug:
                    self._update(slug, slug=new)
            except Exception:
                if new != slug:
                    dest.rename(folder)
                    fs.write_json(folder / "pet.json", original)
                raise
            return Pet(new, name.strip(), dest / pet.sheet.name)
