"""What a user does to and around their install that is not a conversation.

Each subpackage is one service; its own ``__init__`` is its public surface. This root only names them and
exports nothing, so importing one service never imports another.

- ``setup``: ``hermes setup``, ``hermes model`` and first-run onboarding in the terminal.
- ``update``: ``hermes update`` (checks, channels, applying, rollback, the hand-off from ``main``'s updater).
- ``backup``: ``hermes backup`` and ``hermes import`` (archives, quick snapshots, restore).
- ``kanban``: ``hermes kanban`` and ``hermes project`` (board, claims, dispatcher).
"""

__all__: list[str] = []

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["backup", "kanban", "setup", "update"]
