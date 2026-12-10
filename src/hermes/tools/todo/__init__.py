"""The `todo_list` tool: one revisioned task list per conversation, kept in its `ConversationState`.

- `handler`: `todo_list(args, ctx)` (the tool), `board(state)` (the conversation's `TodoBoard`:
  `write`, `restore`, `injection_text` for the row a compaction re-inserts), `restore_from(rows,
  state)` (a resumed session's list from its newest todo result).
"""

__all__ = ["handler"]
