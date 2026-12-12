"""An edit belongs to a tool result. Its line counts never enter the model's context."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FileEdit:
    path: str
    added: int
    removed: int
    host_path: bool
    """Only host edits can be reviewed through the desktop's local checkout."""
