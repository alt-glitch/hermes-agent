"""What a user does to and around their install that is not a conversation.

Each subpackage is one service; its own ``__init__`` is its public surface. This root only names them and
exports nothing, so importing one service never imports another.

- ``setup``: ``hermes setup``, ``hermes model`` and first-run onboarding, as typed steps the terminal, the desktop
  and the RPC server drive.
- ``update``: ``hermes update`` (checks, channels, applying, rollback, the hand-off from ``main``'s updater).
- ``backup``: ``hermes backup`` and ``hermes import`` (archives, quick snapshots, restore).
- ``kanban``: ``hermes kanban``'s verbs (the dispatcher and its workers are ``hermes.kanban``).
- ``projects``: ``hermes project`` (named multi-folder workspaces in ``projects.db``).
- ``memory``: ``hermes memory`` (built-in memory switches and files, the external provider's name).
- ``estop``: ``hermes pause`` and ``hermes resume`` (the reader is ``hermes.core.estop``).
- ``webhooks``: the gateway's dynamic webhook routes (``hermes webhook subscribe``, ``remove``, ``test``).
- ``insights``: ``hermes insights`` (usage over the stored history; ``/insights`` is bound by the CLI).
- ``vault``: ``hermes vault`` (the local encrypted autofill vault, the password managers found).
- ``fallback``: ``hermes fallback`` (the fallback chain listed, added to with ``hermes model``'s picker, checked).
- ``config_upgrade``: a profile's older ``config.yaml`` brought to this build's version on start.
"""

__all__: list[str] = []

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "backup", "config_upgrade", "estop", "fallback", "insights", "kanban", "memory", "projects", "setup", "update",
    "vault", "webhooks",
]
