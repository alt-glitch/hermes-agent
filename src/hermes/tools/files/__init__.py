"""File tools: read_file, write_file, patch, search_files.

- `paths`: path resolution against the conversation's cwd, the read denylist, the write guards,
  redaction of file text, the error envelope.
- `instruction_match` and `review`: one human decision for each edit to agent instructions.
- `ledger`: what the conversation has seen of each file (read-before-write baselines, read dedup).
- `page`: one numbered page of a text file, and the binary / empty / missing answers.
- `write_lock`: serialize edits to the same absolute paths across file tools and gateway renames.
- `read`: the read_file handler. `write`: write_file and the write shared with patch.
- `lint`: the syntax verdict and the fail-closed refusal. `patch`: find-and-replace with the diff.
- `v4a` and `batch`: parse and validate multi-file edits, then publish each checked change.
- `search`: search_files over ripgrep. `completion`: workspace path suggestions.
- `routing`: choose the conversation's active filesystem. `remote` uses a standard-library
  `worker` inside the terminal environment for all four tools when it has its own filesystem.
"""

__all__ = ["completion", "patch", "paths", "read", "routing", "search", "write", "write_lock"]
