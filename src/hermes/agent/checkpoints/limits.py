"""How much the checkpoint store may hold (`checkpoints.*`), apart from the store so a session can read
the policy without loading the store."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Limits:
    """`checkpoints.max_snapshots` (per project), `max_total_size_mb` (0: none), `max_file_size_mb`
    (larger files are never staged; 0: no cap)."""

    max_snapshots: int = 20
    max_total_size_mb: int = 500
    max_file_size_mb: int = 10
