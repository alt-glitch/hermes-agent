"""Files a client attaches to its next send, staged under the profile home.

Each attachment is a directory `<home>/attachments/<id>/` holding the file under its own name and
`meta.json` (name, mime, size and per-block SHA-256). That is where `attachments.storage: hermes-home` (the default)
says the desktop and terminal UI stage attachments, and the directory container backends mount,
so a path the agent is given also opens inside a sandbox. `meta.json` is written last: an id
resolves only once its bytes are complete.
"""

import hashlib
import json
import mimetypes
import os
import stat
import uuid
from contextlib import suppress
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

from hermes.core.fs import write_json
from hermes.rpc.artifact_files import open_regular, uploaded
from hermes.rpc.server import Fail
from hermes.rpc.staging import BLOCK, MAX_BYTES, UNSAFE
from hermes.rpc.types import Attachment, AttachmentId

if TYPE_CHECKING:
    from hermes.core.home import Home


@dataclass(frozen=True, slots=True)
class Attachments:
    home: Home

    def put(self, name: str, mime: str, data: bytes) -> Attachment:
        if len(data) > MAX_BYTES:
            raise Fail("invalid_params", f"an attachment is at most {MAX_BYTES // 2**20} MiB", path="$.data")
        return self._publish(name, mime, BytesIO(data))

    def add_path(self, path: str) -> Attachment:
        source = Path(path)
        if not source.is_absolute():
            raise Fail("invalid_params", "the path must be absolute", path="$.path")
        if not source.is_file():
            raise Fail("not_found", f"no file at {path}", path="$.path")
        size = source.stat().st_size
        if size > MAX_BYTES:
            raise Fail("invalid_params", f"an attachment is at most {MAX_BYTES // 2**20} MiB", path="$.path")
        mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        fd = os.open(source, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise Fail("not_found", "The selected path is no longer a file.", path="$.path")
            return self._publish(source.name, mime, stream)

    def resolve(self, ids: tuple[str, ...]) -> tuple[Attachment, ...]:
        """The records for *ids*, in order. An unknown id is refused: a send never silently drops
        a file the user attached."""
        return tuple(self._record(ident) for ident in ids)

    def available(self, file: Attachment) -> bool:
        try:
            return self._record(file.id) == file
        except Fail:
            return False

    def file(self, ident: str) -> Path:
        """The stored file of a resolved attachment."""
        attachment = self._record(ident)
        return self.home.path / "attachments" / attachment.id / attachment.name

    def _record(self, ident: str) -> Attachment:
        try:
            upload = uploaded(self.home, ident)
            with open_regular(upload.path) as stream:
                for _ in upload.blocks(stream):
                    pass
            return upload.file
        except (OSError, RuntimeError, ValueError):
            raise Fail("not_found", f"no attachment {ident}; upload it with attachments.put first",
                       path="$.attachments") from None

    def _publish(self, name: str, mime: str, source: BinaryIO) -> Attachment:
        mime = mime.strip() or "application/octet-stream"
        # Reserve room for every block digest and the name under the 8 KiB completion record limit.
        if len(mime) > 1024 or len(json.dumps(mime)) > 1024:
            raise Fail("invalid_params", "The attachment MIME type is too long.", path="$.mime")
        ident = uuid.uuid4().hex
        directory = self.home.mkdir("attachments", ident)
        if directory.resolve(strict=True) != directory:
            raise Fail("not_found", "The attachment folder is unavailable.")
        safe = UNSAFE.sub("_", os.path.basename(name.strip())).strip(". ")
        clean = safe.encode("utf-8", "replace")[:200].decode("utf-8", "ignore").rstrip(". ") or "attachment"
        if clean.casefold() == "meta.json":
            clean = "attachment-" + clean
        path = directory / clean
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        created = os.fstat(fd)
        size, digests = 0, []
        try:
            with os.fdopen(fd, "wb") as target:
                while chunk := source.read(BLOCK):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise Fail("invalid_params", "The file grew beyond the attachment limit.", path="$.path")
                    target.write(chunk)
                    digests.append(hashlib.sha256(chunk).hexdigest())
            write_json(directory / "meta.json", {"name": clean, "mime": mime,
                                                   "size": size, "block_sha256": digests}, mode=0o600)
        except BaseException:
            with suppress(OSError):
                if os.path.samestat(created, path.lstat()):
                    path.unlink()
            raise
        return Attachment(id=AttachmentId(ident), name=clean, mime=mime, size=size)
