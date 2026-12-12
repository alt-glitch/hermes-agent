"""Typed conversation messages and their storage boundary.

- `parts` defines user messages, assistant replies and tool results, including summaries and stubs.
- `wire` renders the provider copy and the display copy of a user message.
- `codec` preserves message parts beside the original SQLite columns.
- `rows` decodes a stored message, using `legacy` for older homes that lack parts.
"""

__all__ = ["codec", "foreign"]
