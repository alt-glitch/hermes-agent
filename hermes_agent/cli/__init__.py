"""The `hermes` command line on new code.

- `entry`: the console script; routes argv to a new handler or to the old code (`legacy`).
- `argv`: the one argv scan (`Invocation`).
- `spec`: the command table's types; `table/` holds the table, one module per top-level command.
- `parser`: argparse for the selected command path only, built from the table.
- `completion`: shell completion scripts from the table.
- `context`: what a handler gets (`Context`) and how it declines (`Decline`).
- `stdio`: UTF-8 streams before a new command prints.
- `legacy`: the one seam to the old `hermes_cli.main`.
- `commands/`: the handlers of commands that run on new code.
"""
