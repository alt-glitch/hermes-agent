"""The `hermes` command line.

- `entry`: the console script, from argv to one command path's handler.
- `argv`: the one argv scan (`Invocation`): profile flag, command word, help.
- `spec`: the command table's types; `table/` holds the table, one module per top-level command.
- `parser`: argparse for the selected command path only, built from the table.
- `types`: value parsers the table's arguments name.
- `completion`: shell completion scripts from the table.
- `context`: what a handler gets (`Context`) and how it says a form is not built (`NotBuilt`).
- `container`: NixOS container mode, the whole invocation re-run inside the container.
- `stdio`: UTF-8 streams before a command prints.
- `install`: the install stamp `--version` reads.
- `commands/`: the handlers.
- `repl/`: a one-query chat (`chat -q`, stream-json) and what the terminal UI's launcher shares with it.
"""

__all__ = [
    "argv",
    "commands",
    "completion",
    "container",
    "context",
    "entry",
    "install",
    "paint",
    "parser",
    "repl",
    "spec",
    "stdio",
    "table",
    "types",
]
