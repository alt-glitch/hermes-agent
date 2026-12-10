"""A JSON object file that several processes and its operator update in place.

``update_store(path, fn)`` is the one read-modify-write. Under an exclusive cross-process lock on
``<path>.lock`` it reads the file fresh, parses it strictly, lets *fn* change the entries it means
to change, and atomically replaces the file only when the document changed. A writer never saves a
snapshot it took outside the lock, which would drop whatever another process or a hand edit added
since. A file that exists but is not a JSON object raises :class:`StoreUnreadable` instead of
reading as empty, which would erase every entry on the next save.
"""

from __future__ import annotations

import copy
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

from hermes_constants import mkdir_under_hermes_home
from utils.files import atomic_write_text

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

T = TypeVar("T")


class StoreUnreadable(ValueError):
    """The store exists but is not a readable JSON object; nothing was written."""


def read_store(path: str | Path, empty: Callable[[], dict] = dict) -> dict:
    """The JSON object at *path*; ``empty()`` when there is no file. Raises :class:`StoreUnreadable`
    for anything else: an I/O error, bytes that are not UTF-8, malformed JSON, or a non-object."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")  # a Windows editor's BOM is still the operator's edit
    except FileNotFoundError:
        return empty()
    except (OSError, UnicodeDecodeError) as exc:
        raise StoreUnreadable(f"{path} cannot be read: {exc}") from exc
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise StoreUnreadable(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise StoreUnreadable(f"{path} holds a JSON {type(data).__name__}, not an object")
    return data


@contextmanager
def exclusive_lock(lock_path: Path) -> Iterator[None]:
    """Hold an exclusive lock on *lock_path* against every other open of it, in this process or another.
    flock and msvcrt locks belong to the open file, so two threads conflict like two processes."""
    mkdir_under_hermes_home(lock_path.parent)
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        else:
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


def _dump(doc: dict) -> str:
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def update_store(path: str | Path, fn: Callable[[dict], T], *, empty: Callable[[], dict] = dict,
                 dump: Callable[[dict], str] = _dump) -> T:
    """Apply *fn* to the store's current document and return what *fn* returns.

    *fn* changes the parsed document in place, touching only the entries it means to change; the
    file is rewritten (``dump(doc)``, temp file and rename, mode kept) only when the document
    differs from what was read. ``empty()`` is the document when the file does not exist yet.
    Raises :class:`StoreUnreadable` and writes nothing when the file cannot be parsed; an exception
    from *fn* also writes nothing."""
    path = Path(path)
    with exclusive_lock(path.with_name(path.name + ".lock")):
        doc = read_store(path, empty)
        before = copy.deepcopy(doc)
        result = fn(doc)
        if doc != before:
            atomic_write_text(path, dump(doc), tmp_prefix=f".{path.name}_", preserve_mode=True)
        return result
