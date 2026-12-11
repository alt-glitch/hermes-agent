"""`hermes spotify login|status|logout` (a `[[cli]]` command: `arguments(parser)`, then `run(args, ctx)`)."""

from __future__ import annotations

import argparse
import sys

from hermes_plugin import CliContext

from . import auth


def arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", nargs="?", choices=["login", "status", "logout"], default="login")
    parser.add_argument("--client-id", help="Spotify app client_id (or set HERMES_SPOTIFY_CLIENT_ID)")
    parser.add_argument("--redirect-uri", help="Allow-listed localhost redirect URI for your Spotify app")
    parser.add_argument("--scope", help="Override requested Spotify scopes")
    parser.add_argument("--no-browser", action="store_true", help="Do not attempt to open the browser automatically")
    parser.add_argument("--timeout", type=float, help="Callback/token exchange timeout in seconds")


def _status(ctx: CliContext) -> None:
    status = auth.auth_status(ctx.plugin)
    if not status.get("logged_in"):
        print("spotify: logged out")
        return
    print("spotify: logged in")
    for key in ("auth_type", "client_id", "redirect_uri", "scope", "expires_at", "api_base_url"):
        if status.get(key):
            print(f"  {key}: {status[key]}")


def _logout(ctx: CliContext) -> None:
    print("Logged out of Spotify." if auth.logout(ctx.plugin) else "No auth state found for Spotify.")


def run(args: argparse.Namespace, ctx: CliContext) -> int:
    action = getattr(args, "action", None) or "login"
    try:
        if action == "status":
            _status(ctx)
        elif action == "logout":
            _logout(ctx)
        else:
            auth.login(ctx, args)
    except auth.AuthError as error:
        print(error, file=sys.stderr)
        return 1
    return 0
