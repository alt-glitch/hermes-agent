"""Working memory available to the gateway's private desktop, in MiB."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Memory:
    available_mb: int | None
    limit_mb: int | None


def _value(path: Path) -> int | None:
    try:
        data = path.read_text(encoding="utf-8-sig").strip()
        return int(data) if data.isdigit() else None
    except (OSError, ValueError):
        return None


def _stats(path: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            match line.split():
                case [name, value, *_] if value.isdigit():
                    values[name] = int(value)
    except (OSError, ValueError):
        pass
    return values


def memory(host: Path = Path("/proc/meminfo"), group: Path = Path("/sys/fs/cgroup")) -> Memory:
    """Use the tighter bound. Reclaimable page cache can outlive the last desktop."""
    machine = _stats(host)
    available, total = machine.get("MemAvailable:"), machine.get("MemTotal:")
    limit, usage = _value(group / "memory.max"), _value(group / "memory.current")
    cache_key = "inactive_file"
    if limit is None and usage is None:
        group = group / "memory"
        limit, usage = _value(group / "memory.limit_in_bytes"), _value(group / "memory.usage_in_bytes")
        cache_key = "total_inactive_file"
        if limit is not None and limit >= 1 << 60:  # v1 unlimited sentinel
            limit = None
    bounds = [available // 1024] if available is not None else []
    if limit is not None and usage is not None:
        cache = _stats(group / "memory.stat").get(cache_key, 0)
        working = max(0, usage - cache)
        bounds.append(max(0, limit - working) // 2**20)
    capacity = limit // 2**20 if limit is not None else total // 1024 if total is not None else None
    return Memory(min(bounds) if bounds else None, capacity)
