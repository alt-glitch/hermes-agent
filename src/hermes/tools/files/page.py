"""One page of a text file as read_file shows it: `N|line` rows, each line clamped, with the
answers for binary, empty and missing files. The result dict keeps the key order the model has
always seen (None and empty-list fields left out)."""

import difflib
import os
import stat
from typing import Any, BinaryIO, NamedTuple

_BOM = "\ufeff"
_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "PNG image data"), (b"\xff\xd8\xff", "JPEG image data"), (b"GIF87a", "GIF image data"),
    (b"GIF89a", "GIF image data"), (b"RIFF", "RIFF container (WAV/AVI/WebP family)"), (b"%PDF-", "PDF document"),
    (b"PK\x03\x04", "ZIP archive (also docx/xlsx/jar/apk)"), (b"PK\x05\x06", "ZIP archive (empty)"),
    (b"\x1f\x8b", "gzip compressed data"), (b"BZh", "bzip2 compressed data"), (b"\xfd7zXZ\x00", "xz compressed data"),
    (b"7z\xbc\xaf\x27\x1c", "7-Zip archive"), (b"\x7fELF", "ELF executable"), (b"MZ", "Windows PE executable"),
    (b"\xcf\xfa\xed\xfe", "Mach-O executable (64-bit)"), (b"\xca\xfe\xba\xbe", "Mach-O universal binary / Java class"),
    (b"SQLite format 3\x00", "SQLite database"), (b"OggS", "Ogg container"), (b"fLaC", "FLAC audio"),
    (b"ID3", "MP3 audio (ID3 tag)"), (b"\x00\x00\x00", "ISO media container (MP4/MOV family)"),
    (b"BM", "BMP image data"), (b"II*\x00", "TIFF image data (little-endian)"),
    (b"MM\x00*", "TIFF image data (big-endian)"))
_FIELDS = ("content", "total_lines", "file_size", "truncated", "truncated_lines", "hint", "is_binary", "is_image",
           "error", "not_found", "similar_files")


def result(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"content": "", "total_lines": 0, "file_size": 0, "truncated": False,
                            "is_binary": False, "is_image": False, "not_found": False, **fields}
    return {k: base[k] for k in _FIELDS if base.get(k) is not None and base.get(k) != []}


def numbered(text: str, start: int, max_len: int) -> str:
    """`N|line` rows; exactly one trailing newline ends the last line rather than opening a new one."""
    return "\n".join(f"{i}|{line if len(line) <= max_len else line[:max_len] + '... [truncated]'}"
                     for i, line in enumerate(text.removesuffix("\n").split("\n"), start=start))


def looks_binary(sample: bytes) -> bool:
    """Text iff valid UTF-8, allowing a multibyte sequence cut at the sample's end."""
    if not sample:
        return False
    if b"\x00" in sample:
        return True
    try:
        sample.decode("utf-8")
        return False
    except UnicodeDecodeError as exc:
        if exc.start >= len(sample) - 3:
            try:
                sample[:exc.start].decode("utf-8")
                return False
            except UnicodeDecodeError:
                pass
        return True


def describe_binary(sample: bytes, size: int) -> str:
    kind = next((name for prefix, name in _MAGIC if sample.startswith(prefix)
                 and not (name.startswith("ISO media") and sample[4:8] != b"ftyp")), "unknown binary")
    shown = (f"{size / (1024 * 1024):.1f} MB" if size >= 1024 * 1024 else f"{size / 1024:.1f} KB" if size >= 1024
             else f"{size} bytes")
    return f"Binary file ({kind}, {shown}) — cannot display as text."


def _scan(fh: BinaryIO, offset: int, end: int, clamp: int) -> tuple[list[bytes], int, bytes]:
    """The page as `sed -n 'a,bp' | cut -b1-N` prints it, the newline count and the last byte;
    no line is ever held whole, however long."""
    page: list[bytes] = []
    newlines, lineno, last = 0, 1, b""
    while lineno <= end:
        head = fh.readline(clamp)
        if not head:
            return page, newlines, last
        ended, last = head.endswith(b"\n"), head[-1:]
        while not ended and (more := fh.readline(1 << 20)):
            ended, last = more.endswith(b"\n"), more[-1:]
        if lineno >= offset:
            page.append(head.removesuffix(b"\n") + b"\n")
        newlines, lineno = newlines + ended, lineno + 1
    for chunk in iter(lambda: fh.read(1 << 20), b""):
        newlines, last = newlines + chunk.count(b"\n"), chunk[-1:]
    return page, newlines, last


def read_page(path: str, offset: int, limit: int, max_len: int) -> dict[str, Any]:
    """read_file's page of the regular file at absolute *path* (stat first: a FIFO is never opened)."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return not_regular(path) if os.path.islink(path) else missing(path, _listing(os.path.dirname(path) or "."))
    if not stat.S_ISREG(st.st_mode):
        return not_regular(path)
    with open(path, "rb") as fh:
        sample = fh.read(1000)
        if looks_binary(sample):
            return assemble(Found(st.st_size, sample, [], 0, b""), offset, limit, max_len)
        fh.seek(0)
        lines, newlines, last = _scan(fh, offset, offset + limit - 1, 4 * max_len + 1)
    return assemble(Found(st.st_size, sample, lines, newlines, last), offset, limit, max_len)


class Found(NamedTuple):
    """What one read of a regular file found: its size, its first 1000 bytes, its lines from the page's offset on
    (each cut at `4 * max_len + 1` bytes and ended by a newline, as `sed -n 'a,bp' | cut -b1-N` prints them), its
    newline count and its last byte."""

    size: int
    sample: bytes
    lines: list[bytes]
    newlines: int
    last: bytes


def assemble(found: Found, offset: int, limit: int, max_len: int) -> dict[str, Any]:
    """The page from what a read of the file *found*: one answer for every way the file is read (here, or by shell
    commands where it lives)."""
    size, lines, newlines, last = found.size, found.lines, found.newlines, found.last
    if looks_binary(found.sample):
        return result(is_binary=True, file_size=size, error=describe_binary(found.sample, size))
    end = offset + limit - 1
    text = b"".join(lines).decode("utf-8", errors="replace")
    total = newlines
    ends_newline = (last == b"\n") if size else None
    if size > 0 and ends_newline is False:
        total += 1
    if offset == 1:
        text = text.removeprefix(_BOM)
    truncated = total > end
    if not truncated and text.endswith("\n") and ends_newline is False:
        text = text[:-1]
    if size == 0:
        return result(hint="File is empty (0 bytes).")
    if offset > total > 0:
        return result(total_lines=total, file_size=size, hint=(
            f"Note: offset {offset} is beyond the end of the file ({total} lines total). "
            f"Retry with offset <= {total}."))
    long_line = any(len(line) > max_len for line in text.split("\n"))
    hint = f"Use offset={end + 1} to continue reading (showing {offset}-{end} of {total} lines)" if truncated else None
    return result(content=numbered(text, offset, max_len), total_lines=total, file_size=size,
                  truncated=truncated, hint=hint, truncated_lines=True if long_line else None)


def not_regular(path: str) -> dict[str, Any]:
    return result(error=(f"Cannot read '{path}': not a regular file (directory, dangling symlink, FIFO, socket, "
                         "or device). Reading it could block indefinitely."))


def _listing(directory: str) -> list[str]:
    try:
        return sorted(name for name in os.listdir(directory) if not name.startswith("."))
    except OSError:
        return []


def missing(path: str, listing: list[str]) -> dict[str, Any]:
    """"File not found" with up to 5 similar names among *listing* (the sorted names in its directory, hidden ones
    left out)."""
    directory, name = os.path.dirname(path) or ".", os.path.basename(path)
    lower, (stem, ext) = name.lower(), os.path.splitext(name.lower())
    scored = []
    for entry in listing[:50]:
        score = _similarity(lower, stem, ext, entry.lower())
        if score:
            scored.append((score, os.path.join(directory, entry)))
    scored.sort(key=lambda item: -item[0])
    return result(error=f"File not found: {path}", not_found=True, similar_files=[p for _, p in scored[:5]])


def _similarity(name: str, stem: str, ext: str, entry: str) -> int:
    score = (100 if entry == name else 90 if os.path.splitext(entry)[0] == stem
             else 70 if entry.startswith(name) or name.startswith(entry) else 60 if name in entry
             else 40 if entry in name and len(entry) > 2 else 0)
    if not score and ext and os.path.splitext(entry)[1] == ext:
        score = 30 if len(set(name) & set(entry)) >= max(len(name), len(entry)) * 0.4 else 0
    if not score and difflib.SequenceMatcher(None, name, entry).ratio() >= 0.8:
        score = 50
    return score
