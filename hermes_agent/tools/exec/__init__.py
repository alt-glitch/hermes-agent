"""Command execution: the terminal tool and its local backend.

- `local`: child processes in their own session, read through a deadline (also runs ripgrep).
- `terminal`: the terminal handler (foreground only). `output`: what the model sees of a command's
  output and exit code. `hints`: the one recovery hint for a failed command.
"""
