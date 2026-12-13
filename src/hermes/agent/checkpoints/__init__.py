"""Filesystem checkpoints: snapshots of a conversation's working directories that `/rollback`
lists, diffs and restores, and that `hermes checkpoints` maintains.

- `store`: `CheckpointStore`, the shared shadow git store under `<home>/checkpoints/` (take, list,
  diff, restore, the agent-write ledger); `Checkpoint`, `CheckpointDiff`, `Restored`, `Rollback`,
  `CheckpointError`, `CheckpointsOff`; `render_list` (the `/rollback` listing) and `resolve_ref` (its argument).
- `policy`: `CheckpointPolicy` (the `checkpoints:` config) and `Snapshots`, the `hermes.tools`
  `Mutations` watch that snapshots before a tool changes files.
- `maintenance`: `status`, `prune`, `auto_prune`, `clear`, `clear_legacy`, `footprint_notice`.
- `shadow_git`: git against the store, and the store's on-disk names; `retention`: history rewrites.

Names are imported on first use (PEP 562): a session reads `policy` (checkpoints are off by default);
the store and its maintenance load when snapshots are on or a command asks.
"""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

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
    from hermes.core.home import Home


def move_profile(target: Home, previous: Path, *, environ: Mapping[str, str]) -> tuple[int, int]:
    """Move the checkpoint keys of an agent whose home was just renamed."""
    # Here, not at the top: a session imports this package for its policy and must not load the store
    # (tests/integration/test_agent_import_cost.py).
    from hermes.agent.checkpoints.store import CheckpointStore

    return CheckpointStore.of(target, environ).move_profile(previous)


_LAZY: dict[str, tuple[str, str]] = {
    "Checkpoint": ("hermes.agent.checkpoints.store", "Checkpoint"),
    "CheckpointDiff": ("hermes.agent.checkpoints.store", "CheckpointDiff"),
    "CheckpointError": ("hermes.agent.checkpoints.store", "CheckpointError"),
    "CheckpointPolicy": ("hermes.agent.checkpoints.policy", "CheckpointPolicy"),
    "CheckpointStore": ("hermes.agent.checkpoints.store", "CheckpointStore"),
    "CheckpointsOff": ("hermes.agent.checkpoints.store", "CheckpointsOff"),
    "LegacyArchive": ("hermes.agent.checkpoints.maintenance", "LegacyArchive"),
    "Limits": ("hermes.agent.checkpoints.limits", "Limits"),
    "ProjectStatus": ("hermes.agent.checkpoints.maintenance", "ProjectStatus"),
    "PruneResult": ("hermes.agent.checkpoints.maintenance", "PruneResult"),
    "Restored": ("hermes.agent.checkpoints.store", "Restored"),
    "Rollback": ("hermes.agent.checkpoints.store", "Rollback"),
    "ShadowRepo": ("hermes.agent.checkpoints.maintenance", "ShadowRepo"),
    "Snapshots": ("hermes.agent.checkpoints.policy", "Snapshots"),
    "StoreStatus": ("hermes.agent.checkpoints.maintenance", "StoreStatus"),
    "auto_prune": ("hermes.agent.checkpoints.maintenance", "auto_prune"),
    "clear": ("hermes.agent.checkpoints.maintenance", "clear"),
    "clear_legacy": ("hermes.agent.checkpoints.maintenance", "clear_legacy"),
    "destructive": ("hermes.agent.checkpoints.policy", "destructive"),
    "footprint_notice": ("hermes.agent.checkpoints.maintenance", "footprint_notice"),
    "prune": ("hermes.agent.checkpoints.maintenance", "prune"),
    "render_list": ("hermes.agent.checkpoints.store", "render_list"),
    "resolve_ref": ("hermes.agent.checkpoints.store", "resolve_ref"),
    "status": ("hermes.agent.checkpoints.maintenance", "status"),
}


def __getattr__(name: str) -> object:
    target = _LAZY.get(name)
    if target is None and name in __all__:
        return importlib.import_module(f"{__name__}.{name}")  # a declared submodule
    if target is None:
        raise AttributeError(f"module 'hermes.agent.checkpoints' has no attribute {name!r}")
    value = getattr(importlib.import_module(target[0]), target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})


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
    "move_profile",
    "prune",
    "render_list",
    "resolve_ref",
    "status",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["maintenance", "policy", "store"]
