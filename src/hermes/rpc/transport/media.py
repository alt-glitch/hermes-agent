"""`GET /api/files/stream?path=<file>`: a media file on the server's machine, for a desktop app
whose backend is remote (its `hermes-media://remote` scheme), as `main`'s gateway serves it.

Media types only (audio, video, image), by the file's extension; the bearer is the server token;
`Range: bytes=a-b` is answered 206 with at most `CHUNK` bytes, so a player streams a long file
piece by piece and nothing reads a whole video into memory. Only GET: the WebSocket server's HTTP
parser takes no other method.
"""
from __future__ import annotations

import mimetypes
import os
import re
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from websockets.datastructures import Headers
from websockets.http11 import Response

ROUTE = "/api/files/stream"
CHUNK = 4 * 1024 * 1024
_RANGE = re.compile(r"bytes=(\d*)-(\d*)$")
_MEDIA = ("audio/", "video/", "image/")


def respond(target: str, range_header: str | None) -> Response:
    query = parse_qs(urlsplit(target).query)
    raw = (query.get("path") or [""])[0]
    path = Path(raw.removeprefix("file://")) if raw else None
    if path is None or not path.is_absolute():
        return _plain(HTTPStatus.BAD_REQUEST, "path must be an absolute file path\n")
    mime = mimetypes.guess_type(path.name)[0] or ""
    if not mime.startswith(_MEDIA):
        return _plain(HTTPStatus.FORBIDDEN, "only audio, video and image files are served\n")
    try:
        with path.open("rb") as handle:
            size = os.fstat(handle.fileno()).st_size
            span = _span(range_header, size)
            if span is None:
                return Response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE.value, "Range Not Satisfiable",
                                Headers({"Content-Range": f"bytes */{size}"}), b"")
            start, end = span
            handle.seek(start)
            body = handle.read(end - start + 1)
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return _plain(HTTPStatus.NOT_FOUND, "no such file\n")
    except PermissionError:
        return _plain(HTTPStatus.FORBIDDEN, "the file is not readable\n")
    headers = Headers({"Content-Type": mime, "Accept-Ranges": "bytes", "Cache-Control": "no-store",
                       "Content-Disposition": "inline"})
    if range_header is None and len(body) == size:
        return Response(HTTPStatus.OK.value, "OK", headers, body)
    headers["Content-Range"] = f"bytes {start}-{start + len(body) - 1}/{size}"
    return Response(HTTPStatus.PARTIAL_CONTENT.value, "Partial Content", headers, body)


def _span(header: str | None, size: int) -> tuple[int, int] | None:
    """The inclusive byte span to send, at most `CHUNK` long; None when it lies outside the file."""
    if header is None:
        return (0, min(size, CHUNK) - 1) if size else (0, -1)
    match = _RANGE.match(header.strip())
    if match is None:
        return (0, min(size, CHUNK) - 1) if size else (0, -1)
    first, last = match.groups()
    if not first:  # the last N bytes
        if not last or int(last) == 0:
            return None
        start = max(0, size - int(last))
        return start, size - 1
    start = int(first)
    if start >= size:
        return None
    end = min(int(last) if last else size - 1, size - 1, start + CHUNK - 1)
    return start, end


def _plain(status: HTTPStatus, text: str) -> Response:
    return Response(status.value, status.phrase, Headers({"Content-Type": "text/plain"}), text.encode())
