"""Playlist cover images, standard library only.

Spotify takes a cover as raw base64-encoded JPEG data (`Content-Type: image/jpeg`) of at most 256 KB. The
previous version fetched the image through Hermes' image resolver and re-encoded any format with Pillow;
neither is open to a plugin under API 1, so this one fetches the image itself (public http(s) hosts only,
redirects re-checked) or decodes a `data:` URL, and sends it as it is: a JPEG that fits.
"""

from __future__ import annotations

import base64
import ipaddress
import socket
import urllib.request
from typing import Any
from urllib.parse import unquote_to_bytes, urlparse

from .client import SpotifyError

MAX_COVER_BYTES = 256 * 1024  # Spotify's documented ceiling for the base64 body
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024


def cover_content_type() -> str:
    return "image/jpeg"


def _kind(data: bytes) -> str:
    for magic, name in ((b"\xff\xd8\xff", "JPEG"), (b"\x89PNG", "PNG"), (b"GIF8", "GIF"), (b"RIFF", "WebP")):
        if data.startswith(magic):
            return name
    return "an unknown format"


def _public_host(url: str) -> None:
    """Refuse a URL whose host resolves to this machine or a private network (the model chose the URL)."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SpotifyError("image_url must be an http(s) URL or a data: URL; local file paths are not accepted.")
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except OSError as error:
        raise SpotifyError(f"Could not read the image for the playlist cover: {error}") from None
    for info in infos:
        if not ipaddress.ip_address(str(info[4][0]).split("%")[0]).is_global:
            raise SpotifyError("Could not read the image for the playlist cover: its host is not a public address.")


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        _public_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url: str) -> bytes:
    _public_host(url)
    opener = urllib.request.build_opener(_CheckedRedirects)
    try:
        with opener.open(urllib.request.Request(url, headers={"User-Agent": "hermes-spotify"}), timeout=20) as reply:
            data = reply.read(MAX_DOWNLOAD_BYTES + 1)
    except SpotifyError:
        raise
    except Exception as error:
        raise SpotifyError(f"Could not read the image for the playlist cover: {error}") from None
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise SpotifyError("Could not read the image for the playlist cover: it is larger than 10 MB.")
    return data


def _from_data_url(url: str) -> bytes:
    header, comma, payload = url.partition(",")
    if not comma:
        raise SpotifyError("Could not read the image for the playlist cover: the data: URL has no data.")
    try:
        return base64.b64decode(payload, validate=False) if header.endswith(";base64") else unquote_to_bytes(payload)
    except ValueError as error:
        raise SpotifyError(f"Could not read the image for the playlist cover: {error}") from None


def resolve_cover_image(image_url: str) -> str:
    """*image_url* as the base64 JPEG body Spotify takes. Only an http(s) or `data:` URL is accepted."""
    source = (image_url or "").strip()
    if not source:
        raise SpotifyError("image_url is required for action='upload_cover'.")
    lowered = source.lower()
    if lowered.startswith("data:"):
        data = _from_data_url(source)
    elif lowered.startswith(("http://", "https://")):
        data = _download(source)
    else:
        raise SpotifyError("image_url must be an http(s) URL or a data: URL; local file paths are not accepted.")
    if _kind(data) != "JPEG":
        raise SpotifyError(f"Spotify takes a JPEG playlist cover; this image is {_kind(data)}. Convert it to JPEG "
                           "first (this plugin no longer re-encodes images).")
    encoded = base64.b64encode(data).decode("ascii")
    if len(encoded) > MAX_COVER_BYTES:
        raise SpotifyError("The image is over Spotify's 256 KB cover limit; send a smaller JPEG.")
    return encoded
