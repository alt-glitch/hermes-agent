"""Shared board operations for desktop, gateway and command-line clients.

Boards resolve a user's selection to one database. Moves apply the workflow through
the store and workers identify the process behind a live claim.
"""

__all__ = [
    "acceptance",
    "attachments",
    "boards",
    "cleanup",
    "context",
    "diagnostics",
    "dispatcher",
    "guards",
    "launch",
    "moves",
    "runner",
    "tasks",
    "transfer",
    "triage",
    "workers",
    "workspace",
]
