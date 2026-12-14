"""`hermes lsp ...`: left out of this version (operator, 2026-12-13), so every verb says so plainly and changes
nothing. The command rows and the `lsp` config section stay as `main` has them, for a later build."""

from hermes.cli.context import Context

LEFT_OUT = ("LSP diagnostics are not available in this version of Hermes: file edits are not checked by a language "
            "server, and nothing was installed or started. The `lsp` settings in config.yaml are kept.")


def report(ctx: Context[object]) -> int:
    """`status`, `list` and the bare group: the state, which is that there is no LSP layer."""
    del ctx
    print(LEFT_OUT)
    return 0


def refuse(ctx: Context[object]) -> int:
    """`install`, `install-all`, `restart`, `which`: what was asked cannot be done."""
    del ctx
    print(LEFT_OUT)
    return 1
