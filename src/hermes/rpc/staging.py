"""Completion records for immutable draft and sent files, including pre-checksum uploads."""

import hashlib
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO, NamedTuple

from hermes.rpc.types import Attachment, AttachmentId

BLOCK = 1 << 20
MAX_BYTES = 64 * BLOCK
UNSAFE = re.compile(r"[\x00-\x1f/\\:]")


class Upload(NamedTuple):
    path: Path
    file: Attachment
    digests: tuple[str, ...]

    @classmethod
    def parse(cls, folder: Path, record: BinaryIO) -> Upload:
        raw = record.read(8193)
        if len(raw) > 8192 or not isinstance(meta := json.loads(raw), dict):
            raise PermissionError
        name, mime, size = meta.get("name"), meta.get("mime"), meta.get("size")
        if (not isinstance(name, str) or not name or name in (".", "..") or UNSAFE.search(name)
                or name.casefold() == "meta.json" or not isinstance(mime, str)
                or type(size) is not int or not 0 <= size <= MAX_BYTES):
            raise PermissionError
        hashes = meta.get("block_sha256", [])
        if "block_sha256" in meta and (
            not isinstance(hashes, list) or len(hashes) != (size + BLOCK - 1) // BLOCK
            or not all(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) for value in hashes)
        ):
            raise PermissionError
        return cls(folder / name, Attachment(id=AttachmentId(folder.name), name=name, mime=mime, size=size),
                   tuple(hashes))

    def blocks(self, stream: BinaryIO, offset: int = 0, limit: int = MAX_BYTES) -> Iterator[bytes]:
        """Verify every touched block, even when a range starts or ends partway through one."""
        size = self.file.size
        if os.fstat(stream.fileno()).st_size != size:
            raise PermissionError
        start, stop = offset - offset % BLOCK, min(offset + limit, size)
        stream.seek(start)
        for position in range(start, stop, BLOCK):
            data = stream.read(BLOCK)
            if len(data) != min(BLOCK, size - position):
                raise PermissionError
            if self.digests and hashlib.sha256(data).hexdigest() != self.digests[position // BLOCK]:
                raise PermissionError
            yield data[max(0, offset - position):stop - position]
