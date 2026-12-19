"""`hermes update`, and the first update of an install that still runs `main`.

- ``checkout``: one checkout: git, the tree's own `pm install`, its launcher and whether it answers.
- ``target``: the channel's target on origin and where the checkout stands relative to it.
- ``run``: one update of a git checkout, from its lock to its receipt, ending on the new code
  answering or back on the old.
- ``update_check``: `--check` (and `--check --json` for the desktop).
- ``handoff``: `--desktop-handoff`: wait for the desktop app to exit, update, start it again.
- ``bridge``: `main`'s updater has moved the checkout here and runs this tree's completion script:
  install this tree, or put `main` back, and answer `main` in the format it reads.
- ``parked``: a checkout on another branch than the update branch, or detached: skip, switch or merge.
- ``safety_net``: `main`'s launcher still in place over this tree: finish the install and hand over.
- ``chat``: a chat's `/update`: `hermes update --gateway` started detached, its output and exit status.
- ``backups``: the pre-update backup (`updates.pre_update_backup`): the snapshots this update takes.
- ``configs``: the new build's pass over every profile's config.yaml (`update --migrate-configs`).
- ``skills``: the new build's bundled skills synced into every profile (`update --sync-skills`).
- ``windows_acl``: after an elevated Windows update, the person's access to their home restored.
- ``state_guard``: `main`'s state.db integrity guard, after the snapshot and after the update.
- ``restore``: `main`'s safety nets: what those snapshots prove the update window lost, put back.
- ``fork``: a fork's checkout following the official repository (`upstream`), and its origin pushed after.

Every module this package imports is standard library only (plus `pm` and `hermes.core.fs`, also standard
library only): the bridge and the net run in a bare interpreter before this tree has an environment.
``backups``, ``configs``, ``restore``, ``skills`` and ``state_guard`` read the home (the config, job, skill and SQLite
stores), so only the command imports them.
"""

from hermes.services.update.bridge import main as bridge_main
from hermes.services.update.checkout import Tree
from hermes.services.update.handoff import hand_off
from hermes.services.update.run import EXIT_HELD, Run, update
from hermes.services.update.safety_net import main as handover_main
from hermes.services.update.target import SourceError
from hermes.services.update.update_check import check

__all__ = ["EXIT_HELD", "Run", "SourceError", "Tree", "bridge_main", "check", "hand_off", "handover_main", "update"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["backups", "chat", "checkout", "configs", "fork", "parked", "restore", "skills", "state_guard",
            "windows_acl"]
