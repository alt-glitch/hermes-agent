"""A low-space reminder can use a cached estimate without scanning messages on startup."""

import shutil
from dataclasses import dataclass
from pathlib import Path

_GIB = 1024 ** 3


@dataclass(frozen=True, slots=True)
class Disk:
    size: int
    free: int
    total: int

    @property
    def low(self) -> bool:
        return self.total > 0 and (self.free < 2 * _GIB or (self.free < 20 * _GIB and self.free * 10 < self.total))


def disk(home: Path) -> Disk | None:
    try:
        size = (home / "state.db").stat().st_size
        usage = shutil.disk_usage(home)
    except OSError:
        return None
    return Disk(size, usage.free, usage.total)


def size(value: int) -> str:
    return f"{value / _GIB:.1f} GB" if value >= _GIB else f"{value / 1024 ** 2:.0f} MB"
