"""Attachment manifests published in group history and the viewer right to read their bytes."""

import contextlib
import hashlib
import json
import os
import re
import secrets
import sqlite3
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from hermes.core import fs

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
                and isinstance(self.mime, str) and len(self.mime) <= 127 and _MIME.fullmatch(self.mime) is not None)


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


def published(conn: sqlite3.Connection, home: Path, room: str, event: str, ident: str) -> PublishedFile | None:
    """Only a commitment matching its visible message in this snapshot authorizes a download."""
    tables = {name for name, in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'hosted_room_%'")}
    for table in ("hosted_room_quarantine", "hosted_room_disband_fences"):
        if table in tables and conn.execute(f"SELECT 1 FROM {table} WHERE room_id=?", (room,)).fetchone():
            return None
    if not {"hosted_room_attachments", "hosted_room_attachment_blobs"} <= tables:
        return None
    if not any(row[1] == "viewer_access" for row in conn.execute("PRAGMA table_info(hosted_room_attachments)")):
        return None
    row = conn.execute("""
        SELECT e.payload_json, a.name, a.kind, a.size, a.mime, a.blob_id, a.sha256
        FROM hosted_room_attachments a
        JOIN hosted_room_events e ON e.room_id=a.room_id AND e.event_id=a.event_id
        JOIN hosted_room_attachment_blobs b ON b.blob_id=a.blob_id AND b.sha256=a.sha256 AND b.size=a.size
        WHERE a.room_id=? AND a.event_id=? AND a.attachment_id=? AND a.state='committed'
        AND a.viewer_access=1 AND e.kind IN ('message.user', 'message.member')
        """, (room, event, ident)).fetchone()
    if row is None:
        return None
    payload, name, kind, size, mime, blob, digest = row
    if not isinstance(blob, str) or not re.fullmatch(r"blob_[0-9a-f]{32}", blob):
        return None
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    # Main's startup reconciliation retains published files even after their staging TTL.
    for item in manifest(json.loads(payload).get("attachments")):
        if (item.attachment_id, item.name, item.kind, item.size, item.mime) == (ident, name, kind, size, mime):
            return PublishedFile(item, home / "hosted-room-attachments" / "blobs" / blob, digest)
    return None


# Composer uploads, in main's tables and byte store (gateway/hosted_room_attachments.py and its
# persistence/sqlite/gateway/hosted_room_attachments.py): an upload is retained under its client
# upload id until a post commits it (or its hour runs out); the post binds it to one event and the
# members who were in the room then.

UNCOMMITTED_TTL = 60 * 60
DISBANDED_GRACE = 15 * 60
"""main's DISBANDED_GRACE_SECONDS: a disbanded room's files stay downloadable this long, then go."""
MAX_ROOM_BYTES = 512 * 1024 * 1024
MAX_ROOM_UNCOMMITTED_BYTES, MAX_ROOM_UNCOMMITTED_COUNT = 100 * 1024 * 1024, 64
MAX_GATEWAY_BLOB_BYTES = 2 * 1024 * 1024 * 1024
_UPLOAD_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS hosted_room_attachment_blobs (
        blob_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, size INTEGER NOT NULL CHECK (size > 0),
        ref_count INTEGER NOT NULL CHECK (ref_count > 0), created_at REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS hosted_room_attachments (
        attachment_id TEXT PRIMARY KEY, upload_id TEXT NOT NULL, room_id TEXT NOT NULL, event_id TEXT,
        kind TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL CHECK (size > 0), mime TEXT NOT NULL,
        sha256 TEXT NOT NULL, blob_id TEXT NOT NULL, recipient_member_ids_json TEXT NOT NULL DEFAULT '[]',
        viewer_access INTEGER NOT NULL DEFAULT 0 CHECK (viewer_access IN (0, 1)),
        state TEXT NOT NULL CHECK (state IN ('uploaded', 'committed', 'disbanded')),
        created_at REAL NOT NULL, updated_at REAL NOT NULL, expires_at REAL, catalog_name TEXT,
        UNIQUE (room_id, upload_id), FOREIGN KEY (blob_id) REFERENCES hosted_room_attachment_blobs(blob_id))""",
    "CREATE INDEX IF NOT EXISTS idx_hosted_room_attachments_room_state"
    " ON hosted_room_attachments(room_id, state, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_hosted_room_attachments_expiry ON hosted_room_attachments(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_hosted_room_attachments_event ON hosted_room_attachments(room_id, event_id)",
)


class FileRefused(ValueError):
    """An upload or a manifest this room cannot take; the message is for the user."""


def blob_root(home: Path) -> Path:
    return home / "hosted-room-attachments" / "blobs"


def _sniffed(data: bytes) -> str:
    """main's `_sniff_known_mime`: what the bytes are, for the formats a declared type must match."""
    for magic, mime in ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
                        (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"), (b"BM", "image/bmp"),
                        (b"%PDF-", "application/pdf")):
        if data.startswith(magic):
            return mime
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if b"\x00" not in data:
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return "application/octet-stream"
        return "text/plain"
    return "application/octet-stream"


def kind_of(mime: str, data: bytes) -> Literal["file", "pdf", "image"]:
    """An image or PDF must be what it says; text must be text; any other file is opaque bytes."""
    sniffed = _sniffed(data)
    if mime.startswith("image/"):
        if sniffed != mime:
            raise FileRefused("The image does not match its file type.")
        return "image"
    if mime == "application/pdf":
        if sniffed != mime:
            raise FileRefused("The PDF does not match its file type.")
        return "pdf"
    if mime.startswith("text/") and sniffed != "text/plain":
        raise FileRefused("The text file contains binary data.")
    return "file"


def _fold(name: str) -> str:
    if name.isascii():
        return name.lower()
    return "".join(c for c in unicodedata.normalize("NFKD", name).casefold() if not unicodedata.combining(c))


def stage(conn: sqlite3.Connection, home: Path, room: str, upload: str, name: str, mime: str, data: bytes,
          now: float) -> GroupAttachment:
    """Retain one composer file until a post commits it. The same upload id with the same bytes is
    the same file; with other bytes it is refused."""
    mime = mime.strip().lower()
    entry = GroupAttachment("att_" + "0" * 32, name.strip(), kind_of(mime, data), len(data), mime)
    if not _UPLOAD_ID.fullmatch(upload) or not entry.valid():
        raise FileRefused("This file cannot be attached (name, type or size).")
    for statement in _SCHEMA:
        conn.execute(statement)
    digest = hashlib.sha256(data).hexdigest()
    existing = conn.execute("SELECT attachment_id, kind, name, mime, size, sha256 FROM hosted_room_attachments"
                            " WHERE room_id=? AND upload_id=?", (room, upload)).fetchone()
    if existing is not None:
        if tuple(existing[1:]) != (entry.kind, entry.name, mime, len(data), digest):
            raise FileRefused("This upload id was already used for a different file.")
        return GroupAttachment(existing[0], entry.name, entry.kind, entry.size, mime)
    room_bytes, = conn.execute("SELECT COALESCE(SUM(size), 0) FROM hosted_room_attachments"
                               " WHERE room_id=? AND state!='disbanded'", (room,)).fetchone()
    waiting = conn.execute("SELECT COALESCE(SUM(size), 0), COUNT(*) FROM hosted_room_attachments"
                           " WHERE room_id=? AND state='uploaded'", (room,)).fetchone()
    if room_bytes + len(data) > MAX_ROOM_BYTES or waiting[0] + len(data) > MAX_ROOM_UNCOMMITTED_BYTES \
            or waiting[1] + 1 > MAX_ROOM_UNCOMMITTED_COUNT:
        raise FileRefused("This Group Chat has no room for more files.")
    blob = conn.execute("SELECT blob_id FROM hosted_room_attachment_blobs WHERE sha256=?", (digest,)).fetchone()
    if blob is None:
        total, = conn.execute("SELECT COALESCE(SUM(size), 0) FROM hosted_room_attachment_blobs").fetchone()
        if total + len(data) > MAX_GATEWAY_BLOB_BYTES:
            raise FileRefused("This gateway has no room for more Group Chat files.")
        blob_id = "blob_" + secrets.token_hex(16)
        root = blob_root(home)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        fs.atomic_write(root / blob_id, data, mode=0o600, follow_symlinks=False)
        conn.execute("INSERT INTO hosted_room_attachment_blobs (blob_id, sha256, size, ref_count, created_at)"
                     " VALUES (?, ?, ?, 1, ?)", (blob_id, digest, len(data), now))
    else:
        blob_id = blob[0]
        conn.execute("UPDATE hosted_room_attachment_blobs SET ref_count=ref_count+1 WHERE blob_id=?", (blob_id,))
    ident = "att_" + secrets.token_hex(16)
    conn.execute("INSERT INTO hosted_room_attachments (attachment_id, upload_id, room_id, event_id, kind, name,"
                 " catalog_name, size, mime, sha256, blob_id, recipient_member_ids_json, state, created_at,"
                 " updated_at, expires_at) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, '[]', 'uploaded', ?, ?, ?)",
                 (ident, upload, room, entry.kind, entry.name, _fold(entry.name), len(data), mime, digest, blob_id,
                  now, now, now + UNCOMMITTED_TTL))
    return GroupAttachment(ident, entry.name, entry.kind, entry.size, mime)


def expire(conn: sqlite3.Connection, now: float) -> list[str]:
    """main's `_prune`: a disbanded room's files get their grace period; every file whose time is over (an
    abandoned upload's hour, a disbanded room's grace) loses its row and its blob reference. The blobs no file names
    any more are returned, for `unlink` once this transaction has committed."""
    for statement in _SCHEMA:
        conn.execute(statement)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hosted_rooms'").fetchone():
        conn.execute("UPDATE hosted_room_attachments SET state='disbanded', updated_at=?, expires_at=(SELECT"
                     " room.disbanded_at + ? FROM hosted_rooms AS room WHERE room.room_id ="
                     " hosted_room_attachments.room_id) WHERE state='committed' AND EXISTS (SELECT 1 FROM hosted_rooms"
                     " AS room WHERE room.room_id = hosted_room_attachments.room_id AND room.disbanded_at IS NOT NULL)",
                     (now, DISBANDED_GRACE))
    released = []
    gone = conn.execute("SELECT attachment_id, blob_id FROM hosted_room_attachments WHERE expires_at IS NOT NULL"
                        " AND expires_at <= ?", (now,)).fetchall()
    for ident, blob in gone:
        conn.execute("DELETE FROM hosted_room_attachments WHERE attachment_id=?", (ident,))
        conn.execute("UPDATE hosted_room_attachment_blobs SET ref_count=ref_count-1 WHERE blob_id=? AND ref_count>1",
                     (blob,))
        if conn.execute("DELETE FROM hosted_room_attachment_blobs WHERE blob_id=? AND ref_count=1 AND NOT EXISTS"
                        " (SELECT 1 FROM hosted_room_attachments WHERE blob_id=?)", (blob, blob)).rowcount:
            released.append(blob)
    return released


def unlink(home: Path, blobs: list[str]) -> None:
    for blob in blobs:
        if re.fullmatch(r"blob_[0-9a-f]{32}", blob):
            with contextlib.suppress(OSError):
                (blob_root(home) / blob).unlink()


def commit(conn: sqlite3.Connection, room: str, event: str, ids: tuple[str, ...], recipients: tuple[str, ...],
           now: float) -> tuple[GroupAttachment, ...]:
    """Bind uploads to the post *event* and the members in the room now. A file already bound to this
    post is kept (a resent post); one bound elsewhere, expired or unknown refuses the post."""
    if not ids:
        return ()
    if len(ids) > MAX_COUNT or len(set(ids)) != len(ids):
        raise FileRefused(f"A message can carry up to {MAX_COUNT} different files.")
    for statement in _SCHEMA:
        conn.execute(statement)
    people = json.dumps(sorted(recipients), separators=(",", ":"))
    files = []
    for ident in ids:
        row = conn.execute("SELECT kind, name, size, mime, state, event_id, expires_at FROM hosted_room_attachments"
                           " WHERE room_id=? AND attachment_id=?", (room, ident)).fetchone()
        if row is None or (row[4], row[5]) not in {("uploaded", None), ("committed", event)} or (
                row[4] == "uploaded" and row[6] is not None and row[6] <= now):
            raise FileRefused("A file in this message is no longer available. Attach it again.")
        files.append(GroupAttachment(ident, row[1], row[0], row[2], row[3]))
        conn.execute("UPDATE hosted_room_attachments SET event_id=?, recipient_member_ids_json=?, viewer_access=1,"
                     " state='committed', updated_at=?, expires_at=NULL WHERE attachment_id=? AND state='uploaded'",
                     (event, people, now, ident))
    if sum(f.size for f in files) > MAX_POST:
        raise FileRefused("The files in one message can total at most 25 MB.")
    return tuple(files)


def read(conn: sqlite3.Connection, home: Path, room: str, event: str, ident: str, member: str) -> bytes:
    """The verified bytes of a file committed to *event* for *member*."""
    row = conn.execute("SELECT a.size, a.sha256, a.blob_id, a.recipient_member_ids_json FROM hosted_room_attachments a"
                       " JOIN hosted_room_attachment_blobs b ON b.blob_id=a.blob_id AND b.sha256=a.sha256"
                       " WHERE a.room_id=? AND a.event_id=? AND a.attachment_id=? AND a.state='committed'",
                       (room, event, ident)).fetchone()
    if row is None or member not in json.loads(row[3]) or not re.fullmatch(r"blob_[0-9a-f]{32}", row[2]):
        raise FileRefused("This file is unavailable.")
    path = blob_root(home) / row[2]
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(MAX_FILE + 1)
    if len(data) != row[0] or hashlib.sha256(data).hexdigest() != row[1]:
        raise FileRefused("This file failed its integrity check.")
    return data
