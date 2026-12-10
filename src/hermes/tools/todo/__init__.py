"""The `todo_list` tool: one revisioned task list per conversation, kept in its `ConversationState`.

- `handler`: `todo_list(args, ctx)` (the tool), `board(state)` (the conversation's `TodoBoard`:
  `write`, `restore` for a resumed session, `injection_text` for the row a compaction re-inserts).
"""

__all__ = ["handler"]
