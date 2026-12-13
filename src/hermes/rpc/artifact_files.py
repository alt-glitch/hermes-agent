"""Bounded, read-only delivery of a chat file from its owning machine.

The caller has checked that the visible transcript references this file. A model can still
mention arbitrary paths: allow only the chat's working folder and this profile's output folders.
Never follow a link below either or return a credential store through an alias.
"""

import base64
import hashlib
import mimetypes
import os
import re
import stat
from collections.abc import Generator, Iterator
from contextlib import ExitStack, contextmanager
from io import BytesIO
from pathlib import Path, PurePath, PurePosixPath
from typing import BinaryIO, NamedTuple

from hermes.core.home import Home
from hermes.rpc.artifacts import ArtifactChunk, ArtifactFile, ArtifactSource, DownloadArtifact, TerminalSource
from hermes.rpc.server import Fail
from hermes.rpc.staging import BLOCK, Upload
from hermes.rpc.types import Attachment, AttachmentPart
from hermes.tools import ToolContext
from hermes.tools.exec import TerminalPolicy
from hermes.tools.files.routing import download_remote, preview_remote, terminal_source

_LIMIT = 16 * 1024 * 1024  # same bound as the desktop file preview, before base64
_OUTPUTS = ("artifacts", "output", "outputs", "audio_cache", "image_cache", "video_cache",
            "cache/audio", "cache/images", "cache/videos", "cache/documents", "cache/generated")
_STORES = ("auth.json", "auth.lock", "config.yaml", ".env", ".op.env", ".anthropic_oauth.json", "auth",
           "google_token.json", "google_client_secret.json", "google_oauth_pending.json", "google_oauth.json",
           "webhook_subscriptions.json", "bws_cache.json", "bws_cache.enc.json", "op_cache.json", "photon-sidecar.json",
           "vault", "webapp", "mcp-tokens", "browser-profile", "pairing", "whatsapp/session", "matrix/store")
_PERSONAL = (".ssh", ".aws", ".config", ".kube", ".gnupg", ".netrc", ".npmrc", ".pypirc", ".git-credentials")
_PRIVATE = frozenset((*_STORES, "credentials", "credentials.json", "secrets.json", "id_rsa", "id_ed25519", "_netrc"))


def sensitive(path: PurePath) -> bool:
    parts = [part.casefold().rstrip(" .") for part in path.parts]
    return (any(part.startswith(".") or part in _PRIVATE for part in parts)
            or any("/" in store and f"/{store}/" in f"/{'/'.join(parts)}/" for store in _STORES)
            or path.name.casefold().startswith(("config.yaml.", "auth.json.", "state.db", "vault."))
            or path.suffix.casefold() in {".pem", ".key", ".p12", ".pfx", ".sqlite", ".db"})


def artifact_source(home: Home, cwd: str | None, value: str, guest: str | None) -> ArtifactSource | None:
    """Classify without probing the filesystem. Only absolute profile paths override a guest."""
    if value.startswith(("https://", "http://", "data:")):
        return None
    path = Path(value)
    if path.is_absolute() and path.is_relative_to(home.root):
        return "profile"
    if guest is not None:
        return TerminalSource(token=guest)
    # Desktop can open local exports outside a project, including chats with no cwd.
    # Keep profile files and suspicious paths behind the restricted server read.
    if value.replace("\\", "/").startswith(("//", "/??/")):
        return None
    if value.startswith(("~/", "~\\")):
        path = Path.home() / value[2:]
    elif not path.is_absolute() and cwd:
        path = Path(cwd) / path
    if path.is_relative_to(home.root) or sensitive(path):
        return None
    return "host"


def _allowed(home: Home, cwd: Path | None, path: Path) -> bool:
    if path.is_relative_to(home.path):
        return (any(path.is_relative_to(home / folder) for folder in _OUTPUTS)
                and not sensitive(path.relative_to(home.path)))
    if not cwd or not cwd.is_absolute() or not cwd.name or not path.is_relative_to(cwd):
        return False
    if path.is_relative_to(home.root) or sensitive(path):
        return False
    return not path.as_posix().startswith(("/proc/", "/sys/", "/dev/", "/etc/", "/boot/"))


def credential_aliases(home: Home) -> Iterator[Path]:
    """E.g. ~/.ssh -> ~/keys, with the file requested under ~/keys."""
    for directory in {home.root, home.path}:
        resolved = directory.resolve()
        if resolved != directory:
            yield resolved
    for root, names in ((Path.home(), _PERSONAL), (home.root, _STORES), (home.path, _STORES)):
        for name in names:
            store = root / name
            if store.is_symlink():
                yield store.resolve()


class DirectoryIdentity(NamedTuple):
    path: Path
    info: os.stat_result

    def verify(self, opened: int | None = None) -> None:
        current = os.fstat(opened) if opened is not None else self.path.lstat()
        if not os.path.samestat(self.info, current):
            raise Fail("conflict", "The workspace changed. Refresh the project files.")

    @contextmanager
    def opened(self, directory: Path | None = None) -> Generator[int]:
        """Pin this listed directory or a descendant through an operation on its descriptor."""
        with ExitStack() as stack:
            fd = _directory(stack, directory or self.path, self)
            if fd is None:
                raise Fail("unsupported", "This host cannot pin the listed folder.")
            yield fd


def _directory(stack: ExitStack, path: Path, root: DirectoryIdentity | None) -> int | None:
    if root and not path.is_relative_to(root.path):
        raise PermissionError
    if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        if root:
            root.verify()
            stack.callback(root.verify)
        return None
    at: int | None = None
    for depth, part in enumerate(path.parts, 1):
        at = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
        stack.callback(os.close, at)
        if root and depth == len(root.path.parts):
            root.verify(at)
    return at


@contextmanager
def open_regular(path: Path, *, root: DirectoryIdentity | None = None) -> Generator[BinaryIO]:
    with ExitStack() as stack:
        # Walk the absolute path via open directories on POSIX. Renaming an ancestor between
        # checks cannot redirect the next open. Check file identity on every platform.
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise PermissionError
        if (at := _directory(stack, path.parent, root)) is not None:
            fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=at)
        else:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        file = stack.enter_context(os.fdopen(fd, "rb"))
        opened = os.fstat(fd)
        if not os.path.samestat(before, opened) or opened.st_nlink != 1 or path.resolve(strict=True) != path:
            raise PermissionError
        yield file


def _regular(path: Path | Upload, *, root: DirectoryIdentity | None = None) -> bytes:
    with open_regular(path.path if isinstance(path, Upload) else path, root=root) as file:
        data = None
        if os.fstat(file.fileno()).st_size <= _LIMIT:
            data = b"".join(path.blocks(file)) if isinstance(path, Upload) else file.read(_LIMIT + 1)
        if data is None or len(data) > _LIMIT:
            raise Fail("invalid_params", "This file exceeds the 16 MiB remote preview limit.")
        return data


def _thumbnail(mime: str, data: bytes) -> tuple[str, bytes]:
    """Return a still without metadata. SVG stays an inert image in the renderer."""
    from PIL import Image, ImageOps

    if not mime.startswith("image/"):
        raise PermissionError
    if mime == "image/svg+xml":
        if len(data) > 512 * 1024:
            raise ValueError
        return mime, data
    try:
        with Image.open(BytesIO(data), formats=("PNG", "JPEG", "GIF", "WEBP", "BMP", "AVIF")) as image:
            if image.width * image.height > 24_000_000:
                raise ValueError
            image.thumbnail((384, 384))
            still = ImageOps.exif_transpose(image).convert("RGBA")
            still.info.clear()
            out = BytesIO()
            still.save(out, format="PNG")
            return "image/png", out.getvalue()
    except (Image.DecompressionBombError, SyntaxError, OverflowError) as error:
        raise ValueError from error


def _file(mime: str, data: bytes, thumbnail: bool) -> ArtifactFile:
    if thumbnail:
        mime, data = _thumbnail(mime, data)
    return ArtifactFile(mime=mime, data=base64.b64encode(data).decode("ascii"))



_CHUNK = BLOCK
_MAX_EXPORT = 256 * _CHUNK


class GuestFile(NamedTuple):
    ctx: ToolContext
    selected: TerminalPolicy
    path: str
    source: str


class Delivery(NamedTuple):
    mime: str
    content: Path | bytes | GuestFile | Upload


def preview(file: Delivery, thumbnail: bool) -> ArtifactFile:
    content = file.content
    if isinstance(content, GuestFile):
        data = preview_remote(content.ctx, content.selected, content.path, _LIMIT, source=content.source)
        if data is None:
            raise PermissionError
    else:
        data = content if isinstance(content, bytes) else _regular(content)
    return _file(file.mime, data, thumbnail)


def _version(info: os.stat_result) -> list[int]:
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def entry_version(source: str, path: Path, info: os.stat_result) -> str:
    return hashlib.sha256(repr((source, str(path), *_version(info))).encode()).hexdigest()


def _host_chunk(content: Path | Upload, offset: int, *, root: DirectoryIdentity | None = None,
                listed: tuple[str, str] | None = None) -> tuple[bytes, list[int]]:
    path = content.path if isinstance(content, Upload) else content
    with open_regular(path, root=root) as stream:
        info = os.fstat(stream.fileno())
        if listed and entry_version(listed[0], path, info) != listed[1]:
            raise Fail("conflict", "The workspace file changed. Refresh the folder before downloading.")
        version = _version(info)
        if info.st_size > _MAX_EXPORT:
            raise Fail("invalid_params", "This file exceeds the 256 MiB download limit.")
        if isinstance(content, Upload):
            data = b"".join(content.blocks(stream, offset, _CHUNK))
        else:
            stream.seek(offset)
            data = stream.read(_CHUNK)
        if _version(os.fstat(stream.fileno())) != version or _version(path.lstat()) != version:
            raise Fail("conflict", "The file changed during download.")
        return data, version


def _chunk(offset: int, size: int, data: bytes, token: str) -> ArtifactChunk:
    if not offset <= size <= _MAX_EXPORT or (offset and offset == size) or len(data) != min(_CHUNK, size - offset):
        raise Fail("invalid_params", "Invalid file download range.")
    return ArtifactChunk(data=base64.b64encode(data).decode("ascii"), size=size, version=token)


def read_verified(path: Path, size: int, digest: str) -> bytes:
    """A room file has a single digest, so verify the bytes before releasing any range."""
    try:
        if path.parent.resolve(strict=True) != path.parent:
            raise PermissionError
        with open_regular(path) as stream:
            data = stream.read(size + 1)
    except (OSError, RuntimeError):
        raise Fail("not_found", "The group attachment is unavailable.") from None
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise Fail("conflict", "The group attachment changed.")
    return data


def download_verified(path: Path, size: int, digest: str, offset: int) -> ArtifactChunk:
    data = read_verified(path, size, digest)
    return _chunk(offset, size, data[offset:offset + _CHUNK], digest)


def download_entry(path: Path, root: DirectoryIdentity, source: str, version: str, offset: int) -> ArtifactChunk:
    if not 0 <= offset < _MAX_EXPORT:
        raise Fail("invalid_params", "Invalid file offset.")
    data, info = _host_chunk(path, offset, root=root, listed=(source, version))
    return _chunk(offset, info[2], data, version)


def download(file: Delivery, request: DownloadArtifact) -> ArtifactChunk:
    """Keep no open handles between requests. Every chunk comes from one checked file."""
    offset = request.offset
    if request.delivery.thumbnail or not 0 <= offset < _MAX_EXPORT or bool(offset) != bool(request.version):
        raise Fail("invalid_params", "Invalid file offset or download version.")
    content = file.content
    if isinstance(content, GuestFile):
        data, version = download_remote(content.ctx, content.selected, content.path, _MAX_EXPORT,
                                       source=content.source, offset=offset, length=_CHUNK)
        size = version[2]
        stamp = (content.source, version)
    elif isinstance(content, (Path, Upload)):
        data, version = _host_chunk(content, offset)
        size = version[2]
        stamp = (str(content.path if isinstance(content, Upload) else content), version)
    else:
        size = len(content)
        data = content[offset:offset + _CHUNK]
        stamp = ("inline", hashlib.sha256(content).hexdigest())
    token = hashlib.sha256(repr((request.delivery, stamp)).encode()).hexdigest()
    if request.version is not None and request.version != token:
        raise Fail("conflict", "The file changed during download.")
    return _chunk(offset, size, data, token)


def uploaded(home: Home, ident: str) -> Upload:
    if not re.fullmatch(r"[0-9a-f]{32}", ident):
        raise PermissionError
    folder = home.path / "attachments" / ident
    with open_regular(folder / "meta.json") as record:
        return Upload.parse(folder, record)


def staged(home: Home, part: AttachmentPart) -> Delivery:
    """The verified user row names one staged file, never the original local path."""
    upload = uploaded(home, part.attachment)
    if upload.file.name != part.name or upload.file.mime != part.mime:
        raise PermissionError
    return Delivery(mimetypes.guess_type(part.name)[0] or part.mime, upload)


def preview_staged(home: Home, file: Attachment, thumbnail: bool) -> ArtifactFile:
    """A draft has no message yet. Verify its receipt against this profile's completed upload."""
    upload = uploaded(home, file.id)
    if upload.file != file:
        raise PermissionError
    return _file(mimetypes.guess_type(file.name)[0] or file.mime, _regular(upload), thumbnail)


def embedded(value: str) -> Delivery:
    """Legacy image parts can contain inline data. Never dereference a URL from imported history."""
    head, sep, payload = value.partition(",")
    if not sep or not re.fullmatch(r"data:image/(?:png|jpeg|gif|webp|avif|bmp|svg\+xml);base64", head, re.I):
        raise PermissionError
    if len(payload) > 4 * ((_LIMIT + 2) // 3):
        raise PermissionError
    data = base64.b64decode(payload, validate=True)
    if not data or len(data) > _LIMIT:
        raise PermissionError
    return Delivery(head[5:-7].lower(), data)


def checked_path(home: Home, folder: str | None, value: str) -> Path:
    if any(part.replace("\\", "/").startswith(("//", "/??/")) for part in (value, folder or "")):
        raise PermissionError
    cwd = Path(folder) if folder else None
    path = Path(value).expanduser()
    if not path.is_absolute() and cwd:
        path = cwd / path
    if (not path.is_absolute() or ".." in path.parts or ":" in str(path)[len(path.drive):]
            or not _allowed(home, cwd, path) or path.resolve(strict=True) != path
            or any(path.is_relative_to(alias) for alias in credential_aliases(home))):
        raise PermissionError
    return path


def folder_entries(home: Home, path: Path, *, scan_limit: int | None = None,
                   root: DirectoryIdentity | None = None) -> Iterator[str]:
    """Direct children only. No file contents, links or hidden entries."""
    for name, info in listed_entries(home, path, scan_limit=scan_limit, root=root):
        yield name + "/" if stat.S_ISDIR(info.st_mode) else name


def listed_entries(home: Home, path: Path, *, scan_limit: int | None = None,
                   root: DirectoryIdentity | None = None) -> Iterator[tuple[str, os.stat_result]]:
    """Keep the metadata that admitted an entry. A second lookup could silently bind a replacement."""
    with ExitStack() as stack:
        fd = _directory(stack, path, root)
        entries = stack.enter_context(os.scandir(fd if fd is not None and os.scandir in os.supports_fd else path))
        aliases = set(credential_aliases(home))
        for index, entry in enumerate(entries):
            if index == scan_limit:
                raise OverflowError
            target = path / entry.name
            if (not entry.name.isprintable() or sensitive(target) or entry.is_symlink()
                    or target.is_relative_to(home.root) or target in aliases):
                continue
            info = entry.stat(follow_symlinks=False)
            if ((stat.S_ISDIR(info.st_mode) and not target.is_junction())
                    or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
                yield entry.name, info


def read(home: Home, folder: str | None, value: str, *, thumbnail: bool = False,
         root: DirectoryIdentity | None = None) -> ArtifactFile:
    path = checked_path(home, folder, value)
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return _file(mime, _regular(path, root=root), thumbnail)


def reference(ctx: ToolContext, selected: TerminalPolicy, folder: str | None, value: str, *,
              source: ArtifactSource | None = None) -> Delivery:
    """A terminal-relative reference never falls back to a same-named file on another machine."""
    mime = mimetypes.guess_type(value)[0] or "application/octet-stream"
    if source == "profile":
        return Delivery(mime, checked_path(ctx.home, None, value))
    guest = terminal_source(ctx, selected)
    if source is not None and source != (TerminalSource(token=guest) if guest else "host"):
        raise PermissionError
    if guest:
        if sensitive(PurePosixPath(value)):
            raise PermissionError
        return Delivery(mime, GuestFile(ctx, selected, value, guest))
    return Delivery(mime, checked_path(ctx.home, folder, value))
