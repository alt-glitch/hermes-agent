"""`hermes update`, and the first update of an install that still runs `main`.

- ``_tree``: one checkout: git, the tree's own `pm install`, its launcher and whether it answers.
- ``_source``: the channel's target on origin and where the checkout stands relative to it.
- ``_run``: one update of a git checkout, from its lock to its receipt, ending on the new code
  answering or back on the old.
- ``_check``: `--check` (and `--check --json` for the desktop).
- ``_handoff``: `--desktop-handoff`: wait for the desktop app to exit, update, start it again.
- ``_bridge``: `main`'s updater has moved the checkout here and runs this tree's completion script:
  install this tree, or put `main` back, and answer `main` in the format it reads.
- ``_net``: `main`'s launcher still in place over this tree: finish the install and hand over.
- ``backups``: what an update saves before it moves code (`updates.pre_update_backup`: quick snapshots of every
  profile, or those and a zip of the root); called by the command line, never by the bridge.

Every module here is standard library only (plus `pm` and `hermes.core.fs`, also standard library
only): the bridge and the net run in a bare interpreter before this tree has an environment.
"""

from hermes.services.update._bridge import main as bridge_main
from hermes.services.update._check import check
from hermes.services.update._handoff import hand_off
from hermes.services.update._net import main as handover_main
from hermes.services.update._run import EXIT_HELD, Run, update
from hermes.services.update._source import SourceError
from hermes.services.update._tree import Tree

__all__ = ["EXIT_HELD", "Run", "SourceError", "Tree", "bridge_main", "check", "hand_off", "handover_main", "update"]
