"""File tools: read_file, write_file, patch, search_files.

- `paths`: path resolution against the conversation's cwd, the read denylist, the write guards,
  redaction of file text, the error envelope.
- `_ledger`: what the conversation has seen of each file (read-before-write baselines, read dedup).
- `_page`: one numbered page of a text file, and the binary / empty / missing answers.
- `read`: the read_file handler. `write`: write_file and the write shared with patch.
- `_lint`: the syntax verdict and the fail-closed refusal. `patch`: find-and-replace with the diff.
- `search`: search_files over ripgrep.
"""
