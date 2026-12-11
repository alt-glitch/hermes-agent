"""What a user does to and around their install that is not a conversation.

Each subpackage is one service; its own ``__init__`` is its public surface. This root only names them and
exports nothing, so importing one service never imports another.

- ``setup``: ``hermes setup``, ``hermes model`` and first-run onboarding in the terminal.
- ``update``: ``hermes update`` (checks, channels, applying, rollback, the hand-off from ``main``'s updater).
- ``backup``: ``hermes backup`` and ``hermes import`` (archives, quick snapshots, restore).
- ``kanban``: ``hermes kanban`` and ``hermes project`` (board, claims, dispatcher).
- ``insights``: ``hermes insights`` and ``/insights`` (usage over the stored history).
- ``config_upgrade``: a profile's older ``config.yaml`` brought to this build's version on start.
"""

__all__: list[str] = []
