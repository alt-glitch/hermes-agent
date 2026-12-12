"""`hermes tools`: the interactive per-platform tool configuration, and its listing.

Bare `hermes tools` (also with `--summary`) needs a terminal, as main does. `enable`/`disable` write
through the tools package's `change`. The listing is the tools
package's `list_text` over the shipped table, the bundled plugin toolsets and the toolsets of this
profile's enabled plugins; plugins written for main's plugin contract are not loaded, so their
toolsets are not listed, and the listing says which plugins those are.
"""

import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.tools import ToolsDisable, ToolsEnable, ToolsList
    from hermes.tools.toolsets import Table

NO_TERMINAL = ("Error: 'hermes tools' requires an interactive terminal.\n"
               "It cannot be run through a pipe or non-interactive subprocess.\n"
               "Run it directly in your terminal instead.\n")


def main(ctx: Context) -> int:
    if not sys.stdin.isatty():
        sys.stderr.write(NO_TERMINAL)
        return 1
    if ctx.ignores_user_config:
        print("Tool configuration needs access to the profile configuration.", file=sys.stderr)
        return 1
    from hermes.cli.commands.config.read import load
    from hermes.cli.commands.mcp import detail
    from hermes.core.config.store import Unreadable
    from hermes.services.setup import commands, terminal, tools
    from hermes.services.setup.flow import Ctx, Wizard
    from hermes.services.setup.steps import Line
    from hermes.tools.toolsets import Facts, summary_text

    profile = load(ctx)
    if getattr(ctx.args, "summary", False):
        facts = Facts.read(ctx.home.path, profile.env)
        sys.stdout.write(summary_text(plugin_table(ctx), profile.config, profile.env.get, facts, color=profile.color))
        return 0
    setup = Ctx(ctx.home.path, ctx.environ)
    try:
        has_mcp = profile.config.get("mcp_servers") or detail.plugins(ctx)
        flow = tools.standalone(setup, (lambda: _mcp(ctx)) if has_mcp else None)
        wizard = Wizard(setup, flow, cancelled=(Line("  Tool configuration closed."),))
        return terminal.run(wizard, commands.terminal_sign_in(ctx.home.path, ctx.environ)).code
    except (OSError, ValueError, Unreadable) as error:
        print(error, file=sys.stderr)
        return 1


def post_setup(ctx: Context) -> int:
    from hermes.services.setup import commands, terminal, tool_install
    from hermes.services.setup.flow import Ctx, Wizard
    from hermes.services.setup.steps import Line

    if ctx.ignores_user_config:
        print("Post-setup needs access to the profile configuration.", file=sys.stderr)
        return 1
    setup = Ctx(ctx.home.path, ctx.environ)
    flow = tool_install.post_setup(setup, ctx.args.post_setup_key, interactive=sys.stdin.isatty())
    wizard = Wizard(setup, flow, cancelled=(Line("  Post-setup cancelled."),))
    return terminal.run(wizard, commands.terminal_sign_in(ctx.home.path, ctx.environ)).code


def _mcp(ctx: Context[object]) -> None:
    from hermes.cli.commands.mcp import detail, selection
    from hermes.core.config.store import ConfigStore
    from hermes.core.text import sanitize_display_text
    from hermes.services.setup.menu import Choice, Nav
    from hermes.tools.mcp import commands

    local = commands.servers(ctx.home)
    entries = commands.with_plugins(ConfigStore(ctx.home.path).user(), detail.plugins(ctx))
    names = list(entries)
    labels = [sanitize_display_text(name) for name in names]
    picked = Choice("Configure MCP server tools", [*labels, "Back"], searchable=True).pick()
    if isinstance(picked, Nav) or picked == len(names):
        return
    name = names[picked]
    selection.edit(ctx, name, entries[name], plugin=name not in local)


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


def plugin_table(ctx: Context[object]) -> Table:
    from hermes.services.setup.tools import plugin_table as profile_table

    return profile_table(ctx.home, ctx.environ)


def previous_api_plugins(ctx: Context[object]) -> list[str]:
    from hermes.plugins import Plugins, State, has_any

    if not has_any(ctx.home):
        return []
    return [e.id for e in Plugins.open(ctx.home, ctx.environ).entries if e.state is State.PREVIOUS_API]
