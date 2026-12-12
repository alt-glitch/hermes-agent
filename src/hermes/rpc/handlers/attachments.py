"""Files a client attaches to its next send, staged under the profile home.

Each attachment is a directory `<home>/attachments/<id>/` holding the file under its own name and
`meta.json` (name, mime, size). That is where `attachments.storage: hermes-home` (the default)
says the desktop and terminal UI stage attachments, and the directory container backends mount,
so a path the agent is given also opens inside a sandbox. `meta.json` is written last: an id
resolves only once its bytes are complete.
"""

import mimetypes
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.fs import read_json, write_json
from hermes.rpc.server import Fail
from hermes.rpc.types import Attachment, AttachmentId

if TYPE_CHECKING:
    from hermes.core.home import Home

MAX_BYTES = 64 * 1024 * 1024
_ID = re.compile(r"[0-9a-f]{32}")
_UNSAFE = re.compile(r"[\x00-\x1f/\\:]")


def valid_name(name: str) -> bool:
    return bool(name) and name not in (".", "..") and not _UNSAFE.search(name) and name.casefold() != "meta.json"


@dataclass(frozen=True, slots=True)
class Attachments:
    home: Home

    def put(self, name: str, mime: str, data: bytes) -> Attachment:
        if len(data) > MAX_BYTES:
            raise Fail("invalid_params", f"an attachment is at most {MAX_BYTES // 2**20} MiB", path="$.data")
        attachment, target = self._slot(name, mime, len(data))
        target.write_bytes(data)
        return self._publish(attachment, target)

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
        attachment, target = self._slot(source.name, mime, size)
        shutil.copyfile(source, target)
        return self._publish(attachment, target, size=target.stat().st_size)

    def resolve(self, ids: tuple[str, ...]) -> tuple[Attachment, ...]:
        """The records for *ids*, in order. An unknown id is refused: a send never silently drops
        a file the user attached."""
        return tuple(self._record(ident) for ident in ids)

    def file(self, ident: str) -> Path:
        """The stored file of a resolved attachment."""
        attachment = self._record(ident)
        return self.home.path / "attachments" / attachment.id / attachment.name

    def _record(self, ident: str) -> Attachment:
        meta = read_json(self.home.path / "attachments" / ident / "meta.json") if _ID.fullmatch(ident) else None
        if not isinstance(meta, dict) or not valid_name(str(meta.get("name", ""))):
            raise Fail("not_found", f"no attachment {ident}; upload it with attachments.put first",
                       path="$.attachments")
        return Attachment(id=AttachmentId(ident), name=str(meta.get("name", "")), mime=str(meta.get("mime", "")),
                          size=int(meta.get("size", 0)))

    def _slot(self, name: str, mime: str, size: int) -> tuple[Attachment, Path]:
        ident = uuid.uuid4().hex
        directory = self.home.mkdir("attachments", ident)
        clean = _UNSAFE.sub("_", os.path.basename(name.strip())).strip(". ") or "attachment"
        # The completion record must never replace an uploaded file of the same name.
        if clean.casefold() == "meta.json":
            clean = "attachment-" + clean
        attachment = Attachment(id=AttachmentId(ident), name=clean[:200],
                                mime=mime.strip() or "application/octet-stream", size=size)
        return attachment, directory / attachment.name

    def _publish(self, attachment: Attachment, target: Path, *, size: int | None = None) -> Attachment:
        if size is not None and size != attachment.size:
            attachment = Attachment(id=attachment.id, name=attachment.name, mime=attachment.mime, size=size)
        write_json(target.parent / "meta.json", {"name": attachment.name, "mime": attachment.mime,
                                                 "size": attachment.size})
        return attachment
