"""What a user does to and around their install that is not a conversation.

Each subpackage is one service; its own ``__init__`` is its public surface. This root only names them and
exports nothing, so importing one service never imports another.

- ``setup``: ``hermes setup``, ``hermes model`` and first-run onboarding, as typed steps the terminal, the desktop
  and the RPC server drive.
- ``update``: ``hermes update`` (checks, channels, applying, rollback, the hand-off from ``main``'s updater).
- ``backup``: ``hermes backup`` and ``hermes import`` (archives, quick snapshots, restore).
- ``kanban``: ``hermes kanban`` (board verbs, claims, the dispatcher).
- ``projects``: ``hermes project`` (named multi-folder workspaces in ``projects.db``).
- ``memory``: ``hermes memory`` (built-in memory switches and files, the external provider's name).
- ``estop``: ``hermes pause`` and ``hermes resume`` (the reader is ``hermes.core.estop``).
- ``insights``: ``hermes insights`` and ``/insights`` (usage over the stored history).
- ``config_upgrade``: a profile's older ``config.yaml`` brought to this build's version on start.
- ``install``: the install's facts (root, method, channel, checkout, update status) from its stamp.
- ``version``: the version report (``hermes --version`` and ``/version`` on every surface).
- ``uninstall``: ``hermes uninstall`` (keep data, full, data only, the desktop app, the guards on the home).
- ``verify``: ``hermes verify`` (a project's run recipe and the smoke test that runs it).
- ``proxy``: ``hermes proxy`` (a local OpenAI-compatible server forwarding with the user's own login).
"""

__all__: list[str] = []

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["account_usage", "backup", "config_upgrade", "diagnostics", "estop", "insights", "install", "kanban",
            "maintenance", "memory", "migrate", "projects", "proxy", "security", "session_save", "setup",
            "tool_gateway", "uninstall", "update", "verify", "version", "webhooks", "working_diff", "worktrees"]
