"""What the messaging gateway of a profile home has on disk: `gateway.lock`, `gateway.pid` and
`gateway_state.json`, read-only.

A gateway counts as running only on proof: its lock is held and its pid record names a process
whose start time matches, or (a launch-service gateway with no pid file) its state record says it
runs and names such a process. The `hermes.gateway` package owns these files once it is rebuilt;
this reader is the seam to replace with its status call.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core import fs, liveness, proc

_STOPPED = (None, "stopped", "startup_failed")


@dataclass(frozen=True, slots=True)
class GatewayFacts:
    pid: int | None
    state: Mapping[str, Any] = field(default_factory=dict)
    """`gateway_state.json` as written, `{}` when absent or unreadable."""


def read(home: Path) -> GatewayFacts:
    raw = fs.read_json(home / "gateway_state.json")
    state: Mapping[str, Any] = raw if isinstance(raw, dict) else {}
    live = liveness.gateway(home)
    pid = live.pid if live and live.owner else None
    if pid is None and _lock_held(home / "gateway.lock"):
        record = fs.read_json(home / "gateway.pid")
        pid = _live_pid({"pid": record} if isinstance(record, int) else record)
    if pid is None and state.get("gateway_state") not in _STOPPED:
        pid = _live_pid(state)
    return GatewayFacts(pid, state)


def _lock_held(lock: Path) -> bool:
    try:
        fd = os.open(lock, os.O_RDWR | os.O_APPEND)
    except PermissionError:
        return True
    except OSError:
        return False
    try:
        if not fs.try_lock(fd):
            return True
        fs.unlock(fd)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def _live_pid(record: Any) -> int | None:
    if not isinstance(record, dict):
        return None
    try:
        live = proc.ProcessId.read(int(record["pid"]))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if live is None:
        return None
    start = record.get("start_time")
    return None if start is not None and live.start_ticks is not None and start != live.start_ticks else live.pid
