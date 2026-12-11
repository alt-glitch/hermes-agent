"""Filesystem checkpoints: snapshots of a conversation's working directories that `/rollback`
lists, diffs and restores, and that `hermes checkpoints` maintains.

- `store`: `CheckpointStore`, the shared shadow git store under `<home>/checkpoints/` (take, list,
  diff, restore, the agent-write ledger); `Checkpoint`, `CheckpointDiff`, `Restored`, `Rollback`,
  `CheckpointError`, `CheckpointsOff`; `render_list` (the `/rollback` listing) and `resolve_ref` (its argument).
- `policy`: `CheckpointPolicy` (the `checkpoints:` config) and `Snapshots`, the `hermes.tools`
  `Mutations` watch that snapshots before a tool changes files.
- `maintenance`: `status`, `prune`, `auto_prune`, `clear`, `clear_legacy`, `footprint_notice`.
- `shadow_git`: git against the store, and the store's on-disk names; `retention`: history rewrites.
"""

from hermes.agent.checkpoints.maintenance import (
    LegacyArchive,
    ProjectStatus,
    PruneResult,
    ShadowRepo,
    StoreStatus,
    auto_prune,
    clear,
    clear_legacy,
    footprint_notice,
    prune,
    status,
)
from hermes.agent.checkpoints.policy import CheckpointPolicy, Snapshots, destructive
from hermes.agent.checkpoints.store import (
    Checkpoint,
    CheckpointDiff,
    CheckpointError,
    CheckpointsOff,
    CheckpointStore,
    Limits,
    Restored,
    Rollback,
    render_list,
    resolve_ref,
)

__all__ = [
    "Checkpoint",
    "CheckpointDiff",
    "CheckpointError",
    "CheckpointPolicy",
    "CheckpointStore",
    "CheckpointsOff",
    "LegacyArchive",
    "Limits",
    "ProjectStatus",
    "PruneResult",
    "Restored",
    "Rollback",
    "ShadowRepo",
    "Snapshots",
    "StoreStatus",
    "auto_prune",
    "clear",
    "clear_legacy",
    "destructive",
    "footprint_notice",
    "prune",
    "render_list",
    "resolve_ref",
    "status",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["maintenance", "policy", "store"]
