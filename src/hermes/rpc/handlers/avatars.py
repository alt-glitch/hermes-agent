"""Profile photos live in assets/avatar.{png,jpg,webp}. The roster carries
only a change token; clients request the bytes when an orb becomes visible."""

import base64
import stat
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

from hermes.core import fs
from hermes.rpc.server import Fail

_LIMIT = 2_000_000
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}


def _extension(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _paths(folder: Path) -> Iterator[tuple[Path, str]]:
    assets = folder / "assets"
    if assets.is_symlink():
        raise ValueError("Linked profile assets are not supported.")
    for ext in _MIME:
        path = assets / ("avatar" + ext)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_size > _LIMIT:
            raise ValueError("Expected a regular photo file up to 2 MB.")
        yield path, f"{ext}:{info.st_ino}:{info.st_mtime_ns}:{info.st_size}"


def revision(folder: Path) -> str | None:
    """Check the files even when profile.yaml has not changed."""
    try:
        return ",".join(version for _, version in _paths(folder)) or None
    except (OSError, ValueError):
        return None


def read(folder: Path) -> str | None:
    try:
        for path, _ in _paths(folder):
            with path.open("rb") as stream:
                data = stream.read(_LIMIT + 1)
            if len(data) <= _LIMIT and _extension(data) == path.suffix:
                return f"data:{_MIME[path.suffix]};base64," + base64.b64encode(data).decode("ascii")
    except (OSError, ValueError):
        return None
    return None


def _decode(value: str) -> tuple[str, bytes]:
    error = Fail("invalid_params", "Use a PNG, JPEG or WebP photo up to 2 MB.", path="$.avatar")
    prefix, _, encoded = value.partition(",")
    if len(encoded) > 4 * ((_LIMIT + 2) // 3):
        raise error
    try:
        blob = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise error from None
    ext = _extension(blob)
    if ext is None or prefix != f"data:{_MIME[ext]};base64" or len(blob) > _LIMIT:
        raise error
    return ext, blob


@contextmanager
def change(folder: Path, value: str, expected: str | None) -> Generator[None]:
    """Hold the profile lock through this edit. A failed metadata write
    restores the previous photo, including its original file extension."""
    assets = folder / "assets"
    previous = list(_paths(folder))
    if (",".join(token for _, token in previous) or None) != expected:
        raise Fail("conflict", "The avatar changed. Reload before replacing it.", path="$.avatar_revision")
    target = None
    original = {path: path.read_bytes() for path, _ in previous}
    if value:
        ext, blob = _decode(value)
        assets.mkdir(exist_ok=True)
        target = assets / ("avatar" + ext)
        fs.atomic_write(target, blob, mode=0o600)
    try:
        for path in original:
            if path != target:
                path.unlink()
        yield
    except Exception:
        if target and target not in original:
            target.unlink(missing_ok=True)
        for path, data in original.items():
            fs.atomic_write(path, data, mode=0o600)
        raise
