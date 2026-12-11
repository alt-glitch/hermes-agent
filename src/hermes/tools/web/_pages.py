"""What the model is shown of an extracted page: inline base64 images as `[IMAGE: alt]`, raw binary
named instead of dumped, and a page over its character budget as a head+tail window with a footer
naming the saved full text and the read_file call that pages the omitted middle.

The full text is saved under `cache/web/` (capped at 2M characters) and every saved or shown text
is redacted first (TS11: a cut never splits a secret into a fragment redaction no longer sees).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from hermes.core.redact import Mode, Redactor

logger = logging.getLogger("hermes.tools.web")

MAX_STORED_CHARS = 2_000_000
_MD_IMAGE = re.compile(r"!\[(?P<alt>[^\]]*)\]\(\s*data:image/[^;]+;base64,[A-Za-z0-9+/=\s]+\)")
_PAREN_IMAGE = re.compile(r"\(\s*data:image/[^;]+;base64,[A-Za-z0-9+/=\s]+\)")
_BARE_IMAGE = re.compile(r"data:image/[^;]+;base64,[A-Za-z0-9+/=]+")
_BINARY = ((b"SQLite format 3", "SQLite database"), (b"PK\x03\x04", "ZIP archive"), (b"\x1f\x8b", "gzip archive"),
           (b"BZh", "bzip2 archive"), (b"\xfd7zXZ", "xz archive"), (b"7z\xbc\xaf'\x1c", "7-Zip archive"),
           (b"\x7fELF", "ELF executable"), (b"\xcf\xfa\xed\xfe", "Mach-O executable"),
           (b"\x89PNG\r\n\x1a\n", "PNG image"), (b"\xff\xd8\xff", "JPEG image"), (b"GIF8", "GIF image"),
           (b"II*", "TIFF image"), (b"MM\x00*", "TIFF image"), (b"fLaC", "FLAC audio"), (b"OggS", "Ogg audio"))


def images_to_links(text: str) -> str:
    def md(m: re.Match[str]) -> str:
        return f"[IMAGE: {alt}]" if (alt := (m.group("alt") or "").strip()) else "[IMAGE]"
    return _BARE_IMAGE.sub("[IMAGE]", _PAREN_IMAGE.sub("[IMAGE]", _MD_IMAGE.sub(md, text)))


def binary_kind(text: str) -> str:
    head = text[:32].encode("latin-1", "ignore").replace(b"\x00", b"")
    for magic, name in _BINARY:
        sig = magic.replace(b"\x00", b"")
        if sig and head.startswith(sig):
            return name
    return ""


def host_slug(url: str) -> str:
    host = (urlparse(url).hostname or "page").replace(":", "_")
    return re.sub(r"[^A-Za-z0-9._-]", "-", host)[:60].strip("-") or "page"


def write_private(path: Path, text: str) -> None:
    """Replace *path* with *text*, never writing through a link planted at that name."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.is_symlink():
            path.unlink()
    except OSError:
        pass
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(temp, path)


def _store(cache: Path, url: str, content: str) -> str | None:
    path = cache / f"{host_slug(url)}-{hashlib.sha256(url.encode()).hexdigest()[:10]}.md"
    if len(content) > MAX_STORED_CHARS:
        content = content[:MAX_STORED_CHARS] + (f"\n\n[... stored copy truncated at {MAX_STORED_CHARS:,} chars of "
                                                f"{len(content):,}; re-extract a more specific URL for the rest ...]")
    try:
        write_private(path, content)
    except OSError as error:
        logger.debug("Failed to store full web_extract text for %s: %s", url, error)
        return None
    return str(path)


def window(content: str, url: str, limit: int, cache: Path) -> str:
    """*content* whole when within *limit*, else a ~75/25 head+tail window cut on line ends + footer."""
    if len(content) <= limit:
        return content
    head_budget = int(limit * 0.75)
    tail_budget = limit - head_budget
    head, tail = content[:head_budget], content[-tail_budget:]
    if (nl := head.rfind("\n")) > head_budget * 0.5:
        head = head[:nl]
    if 0 <= (nl := tail.find("\n")) < tail_budget * 0.5:
        tail = tail[nl + 1:]
    stored = _store(cache, url, content)
    footer = ["", "─" * 8 + " [TRUNCATED] " + "─" * 8,
              f"Showing {len(head):,} chars (head) + {len(tail):,} chars (tail) of {len(content):,} total clean "
              "characters."]
    if stored:
        footer += [f"Full text saved to: {stored}",
                   f'To read the omitted middle: read_file path="{stored}" offset={head.count(chr(10)) + 2} limit=200  '
                   "(the file is the complete page; raise/lower offset to page through it)."]
    else:
        footer.append("Full text could not be stored; re-run web_extract on a more specific URL or open it in the "
                      "browser for the complete page.")
    footer.append("─" * 29)
    return head + "\n\n[... middle omitted — see footer ...]\n\n" + tail + "\n" + "\n".join(footer)


def present(pages: list[dict[str, Any]], limit: int, cache: Path, redactor: Redactor) -> list[dict[str, Any]]:
    """Each page as the model reads it: url, title, content, error (+ blocked_by_policy)."""
    out = []
    for page in pages:
        url = page.get("url", "")
        raw = page.get("raw_content", "") or page.get("content", "")
        content, error = page.get("content", ""), page.get("error")
        if error:
            if content:
                content = window(images_to_links(str(redactor.redact(content, Mode()))), url, limit, cache)
        elif raw and (kind := binary_kind(raw)):
            content, error = "", (f"URL returned binary content ({kind}), not a page. Download it with the terminal "
                                  "(curl -L -o) and use read_file (SQLite/Office/PDF auto-extract) or terminal "
                                  "utilities on the file.")
        elif raw:
            content = window(images_to_links(str(redactor.redact(raw, Mode()))), url, limit, cache)
        entry = {"url": url, "title": page.get("title", ""), "content": content, "error": error}
        if "blocked_by_policy" in page:
            entry["blocked_by_policy"] = page["blocked_by_policy"]
        out.append(entry)
    return out
