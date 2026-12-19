"""A chat at this terminal that is not the terminal UI: one query answered (`chat -q`, `--format stream-json`)
and what the terminal UI's launcher shares with it (the launch's options, the session `--resume`/`-c` name, the
`--in` directory and the worktree, the consent questions). The interactive classic prompt is gone: the one
terminal UI (`apps/tui`) replaces it (SPEC W3)."""

__all__ = [
    "consent",
    "conversation",
    "directory",
    "display",
    "host",
    "launch",
    "named",
    "single",
    "stream_json",
]
