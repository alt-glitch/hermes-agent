"""`hermes codex-runtime migrate`: the codex app-server runtime is left out of this version (operator, 2026-12-13),
so there is no codex runtime whose `~/.codex/config.toml` the command could project MCP servers into. It says so
plainly, writes nothing and exits 0. The command row, its flags and the `model.openai_runtime` and
`compression.codex_app_server_auto` settings stay as `main` has them, for a later build."""

from hermes.cli.commands.group_help import main as group
from hermes.cli.context import Context

__all__ = ["group", "migrate"]

LEFT_OUT = ("The codex app-server runtime is not available in this version of Hermes, so there is nothing to "
            "migrate: ~/.codex/config.toml was not changed. Turns use Hermes' own runtime.")


def migrate(ctx: Context[object]) -> int:
    del ctx
    print(LEFT_OUT)
    return 0
