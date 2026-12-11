"""A store file on disk: `entries` joined by `DELIMITER`, read strictly, replaced atomically."""
from __future__ import annotations

import time
from pathlib import Path

from hermes.core import fs

DELIMITER = "\n§\n"
BACKUP_FAILED = " (BACKUP FAILED — file unchanged on disk)"


class Unreadable(Exception):
    """The file exists but cannot be read now. Treating it as empty would let the next save wipe it."""


def read_raw(path: Path) -> str:
    """The text, `""` for a missing file. Decoding is strict: a lossy view would be saved back over
    the real bytes. A leading BOM (a Notepad edit) is dropped and newlines read as `\\n`."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return ""
    except OSError as e:
        raise Unreadable(str(path)) from e
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise Unreadable(str(path)) from e
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse(raw: str) -> list[str]:
    """Stripped, non-empty entries. Split on the whole delimiter, so a `§` inside an entry stays."""
    return [entry for entry in (part.strip() for part in raw.split(DELIMITER)) if entry]


def entries(raw: str) -> list[str]:
    """`parse` without repeats (the first occurrence keeps its place)."""
    return list(dict.fromkeys(parse(raw)))


def save(path: Path, items: list[str]) -> None:
    """A new file gets the umask's bits (a shared volume mount must stay readable); a rewritten one
    becomes owner-only. These are the bits users' stores already carry."""
    fs.atomic_write(path, DELIMITER.join(items), mode=0o600 if path.exists() else None)


def backup(path: Path, raw: str) -> str:
    """Copy *raw* to `<file>.bak.<epoch>[.<n>]` and return its path; created exclusively, so two
    snapshots in one second never overwrite each other. A failed copy returns the path it tried,
    marked with `BACKUP_FAILED`."""
    stem = f"{path.name}.bak.{int(time.time())}"
    n = 0
    while True:
        target = path.with_name(stem + (f".{n}" if n else ""))
        try:
            with open(target, "x", encoding="utf-8") as handle:
                handle.write(raw)
            return str(target)
        except FileExistsError:
            n += 1
        except OSError:
            return str(target) + BACKUP_FAILED
