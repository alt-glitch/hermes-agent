"""Unpack a verified artifact into a staging tree, never outside it.

Tar members go through `tarfile`'s `data` filter (no absolute paths, no `..`, no links out of
the tree, no devices); zip members get the same checks by hand. A `.deb` is read as an `ar`
archive (its `data.tar` only, never its scripts) and nothing here executes package content,
except a Windows self-extracting archive on a Windows host.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, BinaryIO

from pm.artifacts.packages import Step, Unpack
from pm.artifacts.target import Target

if TYPE_CHECKING:
    import tarfile


class UnpackError(Exception):
    pass


def unpack(archive: Path, step: Step, staged: Path, target: Target) -> None:
    dest = staged / step.into if step.into else staged
    dest.mkdir(parents=True, exist_ok=True)
    match step.unpack:
        case Unpack.ARCHIVE | Unpack.TREE:
            scratch = Path(tempfile.mkdtemp(prefix=".unpack-", dir=staged))
            _extract(archive, scratch)
            source = _single_dir(scratch) if step.unpack is Unpack.ARCHIVE else scratch
            _merge(source, dest)
            shutil.rmtree(scratch, ignore_errors=True)
        case Unpack.NPM:
            scratch = Path(tempfile.mkdtemp(prefix=".unpack-", dir=staged))
            _extract(archive, scratch)
            source = scratch / "package" / step.pick if step.pick else scratch / "package"
            if not source.is_dir():
                raise UnpackError(f"{archive.name} has no package/{step.pick}")
            _merge(source, dest)
            shutil.rmtree(scratch, ignore_errors=True)
        case Unpack.DEB:
            _unpack_deb(archive, dest, step.prefix, flat=step.flat)
        case Unpack.FILE:
            shutil.copyfile(archive, dest / archive.name)
        case Unpack.VCRT:
            _unpack_vcrt(archive, dest, target)
        case Unpack.SFX:
            if sys.platform != "win32":
                raise UnpackError(f"{archive.name} is a Windows self-extracting archive; stage it on Windows")
            subprocess.run([str(archive), f"-o{dest}", "-y"], check=True, capture_output=True, timeout=900)
        case Unpack.EXTERNAL:
            raise UnpackError("a docker image is pulled by docker, not unpacked by pm")


def _single_dir(root: Path) -> Path:
    children = [c for c in root.iterdir()]
    return children[0] if len(children) == 1 and children[0].is_dir() and not children[0].is_symlink() else root


def _merge(source: Path, dest: Path) -> None:
    """Move *source*'s children into *dest* (later archives of one pin add to earlier ones)."""
    for child in source.iterdir():
        target = dest / child.name
        if target.is_dir() and not target.is_symlink() and child.is_dir() and not child.is_symlink():
            _merge(child, target)
            continue
        if target.exists() or target.is_symlink():
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()
        os.rename(child, target)


def _extract(archive: Path, dest: Path) -> None:
    import tarfile
    import zipfile

    name = archive.name.lower()
    if name.endswith((".zip", ".vsix")) or zipfile.is_zipfile(archive):
        _extract_zip(archive, dest)
        return
    try:
        with tarfile.open(archive) as tar:
            tar.extractall(dest, filter="data")
    except (tarfile.TarError, OSError) as error:
        raise UnpackError(f"{archive.name}: {error}") from error


def _contained(root: Path, relative: str) -> Path:
    parts = PurePosixPath(relative.replace("\\", "/")).parts
    if not parts or parts[0] in ("/", "") or ".." in parts or re.match(r"^[A-Za-z]:", parts[0]):
        raise UnpackError(f"archive member escapes the tree: {relative!r}")
    return root.joinpath(*parts)


def _extract_zip(archive: Path, dest: Path) -> None:
    import zipfile

    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            path = _contained(dest, info.filename)
            mode = info.external_attr >> 16
            if info.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            if stat.S_ISLNK(mode):
                link = zf.read(info).decode("utf-8")
                landing = os.path.normpath(os.path.join(path.parent, link))
                if os.path.isabs(link) or not landing.startswith(str(dest) + os.sep):
                    raise UnpackError(f"symlink {info.filename} -> {link} leaves the tree")
                os.symlink(link, path)
                continue
            with zf.open(info) as source, open(path, "wb") as sink:
                shutil.copyfileobj(source, sink, 1 << 20)
            if mode & 0o111 and os.name != "nt":
                os.chmod(path, 0o755)


def _ar_members(archive: Path) -> dict[str, tuple[int, int]]:
    members: dict[str, tuple[int, int]] = {}
    with archive.open("rb") as handle:
        if handle.read(8) != b"!<arch>\n":
            raise UnpackError(f"{archive.name} is not a .deb (no ar header)")
        while header := handle.read(60):
            if len(header) < 60:
                break
            name = header[:16].decode("ascii", "replace").strip().rstrip("/")
            size = int(header[48:58].decode("ascii").strip())
            members[name] = (handle.tell(), size)
            handle.seek(size + (size & 1), os.SEEK_CUR)
    return members


def _unpack_deb(archive: Path, dest: Path, prefix: str, *, flat: bool) -> None:
    members = _ar_members(archive)
    data = next((n for n in members if n.startswith("data.tar")), None)
    if data is None:
        raise UnpackError(f"{archive.name} has no data.tar")
    import tarfile

    offset, size = members[data]
    with archive.open("rb") as handle, tempfile.TemporaryFile() as payload:
        handle.seek(offset)
        shutil.copyfileobj(_Limited(handle, size), payload)
        payload.seek(0)
        with tarfile.open(fileobj=payload) as tar:
            tar.extractall(dest, filter=_prefix_filter(prefix, flat))


class _Limited:
    def __init__(self, handle: BinaryIO, size: int) -> None:
        self._handle = handle
        self._left = size

    def read(self, n: int = -1) -> bytes:
        if self._left <= 0:
            return b""
        n = self._left if n < 0 else min(n, self._left)
        chunk = self._handle.read(n)
        self._left -= len(chunk)
        return chunk


def _strip(name: str, prefix: str) -> str | None:
    clean = name.lstrip("./") if name.startswith("./") else name.lstrip("/")
    return clean[len(prefix):] if clean.startswith(prefix) and len(clean) > len(prefix) else None


def _prefix_filter(prefix: str, flat: bool):
    import tarfile

    def keep(member: tarfile.TarInfo, path: str) -> tarfile.TarInfo | None:
        relative = _strip(member.name, prefix)
        if relative is None:
            return None
        name, linkname = relative, member.linkname
        if flat:
            name = relative.rsplit("/", 1)[-1]
            if member.isdir() or not (name.startswith("lib") and ".so" in name):
                return None
            if member.issym():
                linkname = member.linkname.rsplit("/", 1)[-1]
        elif member.islnk():
            linked = _strip(member.linkname, prefix)
            if linked is None:
                return None
            linkname = linked
        elif member.issym() and member.linkname.startswith("/"):
            absolute = _strip(member.linkname, prefix)
            if absolute is None:
                return None
            linkname = "../" * relative.count("/") + absolute
        return tarfile.data_filter(member.replace(name=name, linkname=linkname, deep=False), path)

    return keep


def _unpack_vcrt(archive: Path, dest: Path, target: Target) -> None:
    import zipfile

    arch = re.escape(target.arch)
    pattern = re.compile(rf"Contents/VC/Redist/MSVC/[^/]+/{arch}/Microsoft\.VC\d+\.CRT/([^/\\]+\.dll)",
                         re.IGNORECASE)
    found = False
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            match = pattern.fullmatch(info.filename)
            if match is not None:
                (dest / match[1].lower()).write_bytes(zf.read(info))
                found = found or match[1].lower() == "msvcp140.dll"
    if not found:
        raise UnpackError(f"{archive.name} carries no {target.value} msvcp140.dll")
