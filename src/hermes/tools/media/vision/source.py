"""Where an image comes from: a `data:` URL, an http(s) URL, or a file. Every source ends in one
check of size and type (magic bytes, never the name).

- http(s): the SSRF guard and the website blocklist before any request, again on every redirect
  hop, and the connection dials only vetted addresses; a 50 MB stream cap; up to three tries for
  transient failures (timeouts, 429, 5xx), never for a 4xx.
- files: any path when the terminal runs on this host; under a sandboxed backend only the media
  caches under the profile home, since the model's paths name files inside the sandbox. The
  credential stores and secret files are refused as the file tools refuse them.
"""

import base64
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from hermes.core.scalars import parse_float
from hermes.core.units import ByteCount, Seconds, byte_count, seconds
from hermes.tools.files.paths import expand, read_block_error
from hermes.tools.files.paths import resolve as resolve_path
from hermes.tools.net import Blocked, Http, HttpError, TooLarge, UrlPolicy, WebsitePolicy
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs import availability

logger = logging.getLogger(__name__)

MAX_INGEST = byte_count(50 * 1024 * 1024)
MAX_HOST_READ = 250 * 1024 * 1024
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://")
_MEDIA_DIRS = ("cache", "images", "image_cache", "audio_cache", "video_cache", "temp_vision_images",
               "temp_video_files")
_ACCEPT = "image/*,*/*;q=0.8"


class SourceError(Exception):
    """The message is the model's to read."""


@dataclass(frozen=True, slots=True)
class Media:
    data: bytes
    mime: str
    origin: str            # data | http | file


def sniff(data: bytes) -> str | None:
    """The image type its first bytes declare."""
    head = data[:64]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head.startswith(b"BM"):
        return "image/bmp"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        size = int.from_bytes(head[:4], "big")
        limit = 16 if size < 16 else min(size, len(head))
        brands = {head[8:12]} | {head[i:i + 4] for i in range(16, limit - 3, 4)}
        if brands & {b"avif", b"avis", b"av01"}:
            return "image/avif"
        if brands & {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"}:
            return "image/heic"
    return None


def _finalize(data: bytes, origin: str) -> Media:
    if len(data) > MAX_HOST_READ:
        raise SourceError("media exceeds size limit")
    if (mime := sniff(data)) is not None:
        return Media(data, mime, origin)
    if b"<svg" in data[:4096].lower():
        return Media(data, "image/svg+xml", origin)
    raise SourceError("source is not a recognized image")


def resolve(src: str, ctx: ToolContext) -> Media:
    if not isinstance(src, str) or not src.strip():
        raise SourceError("image_url is required")
    s = src.strip()
    if s.startswith("data:"):
        return _finalize(_data_url(s), "data")
    if s.startswith(("http://", "https://")):
        return _finalize(download(s, ctx), "http")
    if _SCHEME.match(s) and not s.lower().startswith("file://"):
        raise SourceError("Unrecognized image source scheme. Use an http(s) URL, a local file path, a file:// URI, "
                          "or a data: URL.")
    return _finalize(_read_file(s[7:] if s.lower().startswith("file://") else s, s, ctx), "file")


def _data_url(s: str) -> bytes:
    header, _, payload = s.partition(",")
    if ";base64" not in header:
        raise SourceError("data: URL must be base64-encoded")
    if (len(payload) * 3) // 4 > MAX_INGEST:
        raise SourceError("data: URL exceeds size limit")
    try:
        return base64.b64decode(payload, validate=True)
    except ValueError as error:
        raise SourceError(f"invalid base64 in data: URL: {error}") from error


def _download_timeout(ctx: ToolContext) -> float:
    env = availability.env(ctx, "HERMES_VISION_DOWNLOAD_TIMEOUT")
    aux = availability.section(ctx, "auxiliary").get("vision")
    configured = aux.get("download_timeout") if isinstance(aux, dict) else None
    return max(1.0, parse_float(env or configured, 30.0))


def _retryable(error: Exception) -> bool:
    if isinstance(error, HttpError):
        return error.status == 429 or error.status >= 500
    return isinstance(error, TimeoutError | ConnectionError) or (
        isinstance(error, OSError) and not isinstance(error, Blocked))


def download(url: str, ctx: ToolContext, *, attempts: int = 3, accept: str = _ACCEPT,
             max_bytes: ByteCount = MAX_INGEST, timeout: Seconds | None = None, label: str = "Image") -> bytes:
    policy = UrlPolicy.from_settings(ctx.config, ctx.environ)
    website = WebsitePolicy.load(ctx.config.user, ctx.home.path)
    if policy.refusal(url) is not None:
        raise SourceError("blocked: unsafe or private URL")
    if (block := website.check(url)) is not None:
        raise SourceError(block.message)

    def gate(hop: str) -> None:
        if (hop_block := website.check(hop)) is not None:
            raise SourceError(hop_block.message)

    http = Http(ctx.environ, policy=policy, cancel=ctx.cancel, timeout=timeout or _download_timeout(ctx))
    for attempt in range(attempts):
        try:
            return http.get(url, headers={"Accept": accept}, max_bytes=max_bytes, gate=gate).body
        except TooLarge as error:
            raise SourceError(f"{label} too large (max {error.limit} bytes)") from error
        except SourceError:
            raise
        except Exception as error:
            if attempt + 1 >= attempts or not _retryable(error):
                if isinstance(error, HttpError):
                    raise ValueError(error.described()) from error
                raise
            logger.warning("%s download failed (attempt %s/%s): %s", label, attempt + 1, attempts, str(error)[:50])
            ctx.cancel.wait(seconds(2 ** (attempt + 1)))
            ctx.cancel.check()
    raise SourceError(f"{label.lower()} download did not run")


def media_roots(ctx: ToolContext) -> list[Path]:
    return [(ctx.home.path / sub).resolve() for sub in _MEDIA_DIRS]


_QUOTES = str.maketrans({"\u2019": "'", "\u2018": "'"})


def _match_key(name: str) -> str:
    """A file name with its invisible variants collapsed: NFC, every Unicode space as U+0020, curly single
    quotes as `'`."""
    out = unicodedata.normalize("NFC", name).translate(_QUOTES)
    return "".join(" " if unicodedata.category(ch) == "Zs" else ch for ch in out)


def on_disk(path: Path) -> Path:
    """*path*, or the one file beside it whose name differs only invisibly: a model retyping a name it was shown
    (macOS puts U+202F before AM/PM in screenshot names) types the plain spelling and can never see why it
    misses (main 273e913b40). Twins are not guessed between. The caller's confinement and read refusals
    still apply to the result."""
    if path.exists():
        return path
    key = _match_key(path.name)
    try:
        matches = [c for c in path.parent.iterdir() if c.name != path.name and _match_key(c.name) == key
                   and c.is_file()]
    except OSError:
        return path
    return matches[0].resolve() if len(matches) == 1 else path


def _read_file(raw: str, src: str, ctx: ToolContext) -> bytes:
    path, resolved = Path(expand(raw, ctx)), on_disk(resolve_path(raw, ctx))
    local = availability.terminal_backend(ctx).lower() in ("local", "")
    if not local and not any(resolved.is_relative_to(root) for root in media_roots(ctx)):
        raise SourceError(f"'{path}' is not reachable inside the sandbox and no active sandbox session is available "
                          "to read it")
    if not resolved.is_file():
        raise SourceError(f"media file not found: '{path}'")
    if (refusal := read_block_error(raw, resolved, ctx)) is not None:
        raise SourceError(refusal)
    size = resolved.stat().st_size
    if size > MAX_HOST_READ:
        raise SourceError("media exceeds size limit")
    with resolved.open("rb") as handle:
        data = handle.read(MAX_HOST_READ + 1)
    if len(data) > MAX_HOST_READ:
        raise SourceError("media exceeds size limit")
    return data
