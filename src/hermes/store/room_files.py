"""Attachment manifests published in group history and the viewer right to read their bytes."""

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

MAX_FILE = 15_000_000
MAX_POST = 25_000_000
MAX_COUNT = 8
_MIME = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*")


@dataclass(frozen=True, slots=True)
class GroupAttachment:
    attachment_id: str
    name: str
    kind: Literal["file", "pdf", "image"]
    size: int
    mime: str

    def valid(self) -> bool:
        return (isinstance(self.attachment_id, str)
                and re.fullmatch(r"att_[0-9a-f]{32}", self.attachment_id) is not None
                and self.kind in ("file", "pdf", "image")
                and type(self.size) is int and 0 < self.size <= MAX_FILE
                and isinstance(self.name, str) and 0 < len(self.name) <= 255 and self.name not in (".", "..")
                and self.name.isprintable() and self.name.strip() == self.name
                and "/" not in self.name and "\\" not in self.name
                and isinstance(self.mime, str) and len(self.mime) <= 127 and _MIME.fullmatch(self.mime) is not None
                and (self.kind != "image" or self.mime.startswith("image/"))
                and (self.kind != "pdf" or self.mime == "application/pdf"))


def manifest(raw: object) -> tuple[GroupAttachment, ...]:
    """A damaged manifest cannot identify a file. Keep the surrounding messages readable."""
    if not isinstance(raw, list) or not 0 < len(raw) <= MAX_COUNT:
        return ()
    try:
        files = tuple(GroupAttachment(**entry) for entry in raw)
    except TypeError:
        return ()
    if any(not item.valid() for item in files):
        return ()
    if sum(item.size for item in files) > MAX_POST or len({item.attachment_id for item in files}) != len(files):
        return ()
    return files


@dataclass(frozen=True, slots=True)
class PublishedFile:
    entry: GroupAttachment
    path: Path
    sha256: str


def published(conn: sqlite3.Connection, home: Path, room: str, event: str, ident: str,
              *, recipient: str | None = None) -> PublishedFile | None:
    """Only a commitment matching its visible message in this snapshot authorizes a download."""
    tables = {name for name, in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'hosted_room_%'")}
    for table in ("hosted_room_quarantine", "hosted_room_disband_fences"):
        if table in tables and conn.execute(f"SELECT 1 FROM {table} WHERE room_id=?", (room,)).fetchone():
            return None
    if not {"hosted_room_attachments", "hosted_room_attachment_blobs"} <= tables:
        return None
    scope = "a.viewer_access" if recipient is None else "a.recipient_member_ids_json"
    if not any("a." + row[1] == scope for row in conn.execute("PRAGMA table_info(hosted_room_attachments)")):
        return None
    row = conn.execute(f"""
        SELECT e.payload_json, a.name, a.kind, a.size, a.mime, a.blob_id, a.sha256, {scope}
        FROM hosted_room_attachments a
        JOIN hosted_room_events e ON e.room_id=a.room_id AND e.event_id=a.event_id
        JOIN hosted_room_attachment_blobs b ON b.blob_id=a.blob_id AND b.sha256=a.sha256 AND b.size=a.size
        WHERE a.room_id=? AND a.event_id=? AND a.attachment_id=? AND a.state='committed'
        AND e.kind IN ('message.user', 'message.member')
        """, (room, event, ident)).fetchone()
    if row is None:
        return None
    payload, name, kind, size, mime, blob, digest, access = row
    if recipient is None:
        if access != 1:
            return None
    else:
        try:
            members = json.loads(access)
        except (TypeError, ValueError):
            return None
        if not isinstance(members, list) or recipient not in members:
            return None
    if not isinstance(blob, str) or not re.fullmatch(r"blob_[0-9a-f]{32}", blob):
        return None
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    # Main's startup reconciliation retains published files even after their staging TTL.
    for item in manifest(json.loads(payload).get("attachments")):
        if (item.attachment_id, item.name, item.kind, item.size, item.mime) == (ident, name, kind, size, mime):
            return PublishedFile(item, home / "hosted-room-attachments" / "blobs" / blob, digest)
    return None
