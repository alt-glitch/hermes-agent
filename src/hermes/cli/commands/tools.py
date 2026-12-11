"""`hermes tools`: the interactive per-platform tool configuration, and its listing.

Bare `hermes tools` (also with `--summary`) needs a terminal, as main does. `enable`/`disable` write
through the tools package's `change`. The listing is the tools
package's `list_text` over the shipped table, the bundled plugin toolsets and the toolsets of this
profile's enabled plugins; plugins written for main's plugin contract are not loaded, so their
toolsets are not listed, and the listing says which plugins those are.
"""

import sys
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt
from hermes.cli.table.tools import Tools

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.tools import ToolsDisable, ToolsEnable, ToolsList

NO_TERMINAL = ("Error: 'hermes tools' requires an interactive terminal.\n"
               "It cannot be run through a pipe or non-interactive subprocess.\n"
               "Run it directly in your terminal instead.\n")


def main(ctx: Context[Tools]) -> int:
    if not sys.stdin.isatty():
        sys.stderr.write(NO_TERMINAL)
        return 1
    raise NotBuilt("hermes tools (the interactive configuration)")


def list_toolsets(ctx: Context[ToolsList]) -> int:
    from hermes.cli.commands.config.read import load
    from hermes.tools.toolsets import Facts, list_text, platform_error

    p = load(ctx)
    table = plugin_table(ctx)
    platform = ctx.args.platform
    if (error := platform_error(table, platform, color=p.color)) is not None:
        sys.stdout.write(error + "\n")
        return 0   # main prints the error and returns None
    sys.stdout.write(list_text(table, p.config, platform, Facts.read(ctx.home.path, p.env), color=p.color))
    if previous := previous_api_plugins(ctx):
        sys.stdout.write(p.paint(f"\nNot loaded (written for the previous plugin API): {', '.join(previous)}\n"
                                 "  Their toolsets are not offered; see `hermes plugins list`.\n", "\033[2m"))
    return 0


def enable(ctx: Context[ToolsEnable]) -> int:
    return _change(ctx, enable=True)


def disable(ctx: Context[ToolsDisable]) -> int:
    return _change(ctx, enable=False)


def _change(ctx: Context[ToolsEnable] | Context[ToolsDisable], *, enable: bool) -> int:
    """`hermes tools enable|disable NAME... [--platform P]`: one locked write of the keys `main` writes
    (`hermes.tools.toolsets.change`); names it refuses are said first, then what it did. Exit 0 as `main`
    (`tools_disable_enable_command` returns None), also after refusing an unknown platform."""
    from hermes.cli.commands.config.read import load
    from hermes.core.config.store import ConfigStore
    from hermes.tools.toolsets import Facts, change, platform_error

    p = load(ctx)
    table = plugin_table(ctx)
    platform = ctx.args.platform
    if (error := platform_error(table, platform, color=p.color)) is not None:
        sys.stdout.write(error + "\n")
        return 0
    sys.stdout.write(change(ConfigStore(ctx.home.path), table, platform, ctx.args.names,
                            enable=enable, facts=Facts.read(ctx.home.path, p.env), color=p.color))
    return 0


def plugin_table(ctx: Context[object]) -> Any:
    """The toolset table with the bundled plugin toolsets and the profile's enabled plugins' toolsets."""
    from hermes.plugins import Plugins, has_any, plugin_toolsets
    from hermes.tools.toolsets import Table

    table = Table.load()
    if not has_any(ctx.home):
        return table
    bundled = {t.key for t in table.plugins}
    extra = [t for t in plugin_toolsets(Plugins.open(ctx.home, ctx.environ)) if t.key not in bundled]
    return Table.load(plugins=(*table.plugins, *extra)) if extra else table


def previous_api_plugins(ctx: Context[object]) -> list[str]:
    from hermes.plugins import Plugins, State, has_any

    if not has_any(ctx.home):
        return []
    return [e.id for e in Plugins.open(ctx.home, ctx.environ).entries if e.state is State.PREVIOUS_API]
