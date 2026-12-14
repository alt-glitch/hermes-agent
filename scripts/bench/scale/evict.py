"""Drop a file's pages from the page cache, so a run starts cold without touching anyone else's cache.

    .venv/bin/python scripts/bench/scale/evict.py <file>...

The drivers evict a fixture's state.db (and its WAL) before each tree: a first page is ~1 s cold and ~20 ms warm on
the scale fixture, so a time measured on whatever the last run left cached says nothing.
"""

import os
import sys
from pathlib import Path


def evict(*paths: Path) -> None:
    for path in paths:
        if not path.exists():
            continue
        fd = os.open(path, os.O_RDONLY)
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        finally:
            os.close(fd)


def evict_home(home: Path) -> None:
    db = home / "state.db"
    evict(db, db.with_name("state.db-wal"))


if __name__ == "__main__":
    evict(*(Path(arg) for arg in sys.argv[1:]))
