"""`hermes browser`: real-profile browsing helpers, as `main`'s hermes_cli/subcommands/browser.py.

`close-profile` ends the browser holding the default profile so its logins can be copied: destructive (unsaved
tabs are lost), so the agent runs it only after the user approved. `export-signins` is the Desktop's: it starts
(or attaches to) this profile's real-profile browser and prints its cookies to the app's private pipe.
"""

import json
import sys
from pathlib import Path
from typing import Any

from hermes.cli.commands import group_help
from hermes.cli.commands.config import effective
from hermes.cli.context import Context
from hermes.core.scalars import parse_bool
from hermes.tools import ConversationState, ToolContext
from hermes.tools.browser import persistent, real_profile
from hermes.tools.browser.local import LaunchError, browser_environ
from hermes.tools.browser.settings import read

# Fields Electron's `cookies.set` can carry; the rest of CDP's cookie record has no partition-side equivalent.
_COOKIE_FIELDS = ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "session", "sameSite")


def _tools(ctx: Context[Any]) -> ToolContext:
    env = effective.secrets(ctx)
    config = effective.config(ctx, "hermes browser", env)
    return ToolContext(ctx.home, ctx.home.path, env, config, "browser", "cli", ConversationState())


def close_profile(ctx: Context[Any]) -> int:
    tools = _tools(ctx)
    env = browser_environ(tools)
    browser = getattr(ctx.args, "browser", None) or real_profile.default_browser(env)
    if not browser or browser == real_profile.UNSUPPORTED_CHANNEL:
        print("✗ No supported Chromium default browser detected.", file=sys.stderr)
        return 1
    src = real_profile.data_dir(browser, env)
    if not src:
        print(f"✗ Could not resolve the {browser} profile directory.", file=sys.stderr)
        return 1
    closed, message = real_profile.close_holding(src, read(tools).real_profile_pin)
    if closed:
        print(f"✓ {message}")
        return 0
    print(f"✗ {message}", file=sys.stderr)
    return 1


def _portable(cookie: dict[str, object]) -> dict[str, object] | None:
    """The fields the app's partition takes, or None for a cookie it cannot hold faithfully: a partitioned
    (CHIPS) cookie set unpartitioned would be sent in every top-level context, a wider scope than the site gave."""
    if cookie.get("partitionKey") or not cookie.get("name") or not cookie.get("domain"):
        return None
    return {k: cookie[k] for k in _COOKIE_FIELDS if k in cookie}


def export(tools: ToolContext) -> dict[str, object]:
    """`{"status": "disabled"}` when consent is off (the app clears what it imported), `{"status": "error",
    "error": ...}` when the real-profile browser cannot serve, else the cookies it holds. Only this process's
    hold on the browser is released afterwards: a conversation using it keeps it."""
    settings = read(tools)
    home = Path(tools.home.path)
    if not settings.real_profile:
        real_profile.revoke(home)
        return {"status": "disabled"}
    try:
        with real_profile.home_lock(home):
            launch, error = real_profile.plan(tools, settings, settings.real_profile_pin,
                                              settings.real_profile_autoclose)
            if launch is None:
                return {"status": "error", "error": error}
            lease = persistent.acquire(tools, launch.settings, persistent.Hooks(launch.prepare, launch.verify))
    except LaunchError as exc:
        return {"status": "error", "error": str(exc)}
    try:
        raw = real_profile.live_cookies(lease.cdp_url, tools.environ)
    finally:
        lease.stop()
    if raw is None:
        return {"status": "error", "error": "could not read cookies from the real-profile browser: no answer"}
    cookies = [c for c in map(_portable, raw) if c is not None]
    return {"status": "ok", "cookies": cookies, "skipped": len(raw) - len(cookies)}


def export_signins(ctx: Context[Any]) -> int:
    """Refuses an interactive stdout: the output is cookie values, meant for the Desktop's pipe."""
    if not parse_bool(getattr(ctx.args, "json", False), False) or sys.stdout.isatty():
        print("✗ export-signins is used by Hermes Desktop; it prints cookie values and needs --json "
              "with stdout redirected to a pipe.", file=sys.stderr)
        return 2
    result = export(_tools(ctx))
    sys.stdout.write(json.dumps(result, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return 0 if result["status"] != "error" else 1


def usage(ctx: Context[Any]) -> int:
    """The bare group prints its help and exits 2, as main's."""
    group_help.main(ctx)
    return 2
