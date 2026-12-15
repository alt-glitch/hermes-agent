"""`hermes browser`: real-profile browsing helpers, as `main`'s hermes_cli/subcommands/browser.py.

`close-profile` ends the browser holding the default profile so its logins can be copied: destructive (unsaved
tabs are lost), so the agent runs it only after the user approved. `export-signins` is the Desktop's: it starts
(or attaches to) this profile's real-profile browser and prints its cookies to the app's private pipe.
"""

import json
import sys
from typing import Any

from hermes.cli.commands.config import effective
from hermes.cli.context import Context
from hermes.core.scalars import parse_bool
from hermes.tools import ConversationState, ToolContext
from hermes.tools.browser import real_profile


def _tools(ctx: Context[Any]) -> ToolContext:
    env = effective.secrets(ctx)
    config = effective.config(ctx, "hermes browser", env)
    return ToolContext(ctx.home, ctx.home.path, env, config, "browser", "cli", ConversationState())


def close_profile(ctx: Context[Any]) -> int:
    closed, message = real_profile.close_default(_tools(ctx), getattr(ctx.args, "browser", None))
    if closed:
        print(f"✓ {message}")
        return 0
    print(f"✗ {message}", file=sys.stderr)
    return 1


def export_signins(ctx: Context[Any]) -> int:
    """Refuses an interactive stdout: the output is cookie values, meant for the Desktop's pipe."""
    if not parse_bool(getattr(ctx.args, "json", False), False) or sys.stdout.isatty():
        print("✗ export-signins is used by Hermes Desktop; it prints cookie values and needs --json "
              "with stdout redirected to a pipe.", file=sys.stderr)
        return 2
    result = real_profile.export_signins(_tools(ctx))
    sys.stdout.write(json.dumps(result, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0 if result["status"] != "error" else 1
