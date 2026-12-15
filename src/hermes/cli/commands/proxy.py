"""`hermes proxy`: a local OpenAI-compatible server that forwards with the user's own login (`main`'s
`hermes_cli/proxy/cli.py`). `start` runs it in the foreground; `status` says which upstream is
ready, resolving each login as a request would (a due login is refreshed, as on `main`); `providers`
lists them. Messages and the banner go to stderr, the two listings to stdout."""

import asyncio
import sys
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.services.proxy import server
from hermes.services.proxy.upstream import UPSTREAMS, Profile, Unready, upstream

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.proxy import Proxy, Start

_USAGE = """hermes proxy — local OpenAI-compatible proxy that attaches your
OAuth-authenticated provider credentials to outbound requests.

Subcommands:
  hermes proxy start [--provider nous|xai] [--host 127.0.0.1] [--port 8645]
      Run the proxy in the foreground.
  hermes proxy status
      Show which upstream adapters are ready.
  hermes proxy providers
      List available upstream providers.
"""


def _profile(ctx: Context[object], command: str) -> Profile:
    environ = effective.secrets(ctx)
    config = effective.config(ctx, command, environ)
    return Profile(ctx.home.path, environ, config.data)


def _url_host(host: str) -> str:
    """*host* as a URL authority: an IPv6 literal bracketed (its zone's `%` escaped)."""
    host = host.strip()
    inner = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    return f"[{inner.replace('%', '%25')}]" if ":" in inner else host


def usage(ctx: Context[Proxy]) -> int:
    print(_USAGE, file=sys.stderr)
    return 0


def providers(ctx: Context[object]) -> int:
    print("Available proxy upstream providers:")
    profile = _profile(ctx, "hermes proxy providers")
    for name in sorted(UPSTREAMS):
        print(f"  {name}  — {upstream(name, profile).display}")
    return 0


def status(ctx: Context[object]) -> int:
    print("Hermes proxy upstream adapters\n")
    profile = _profile(ctx, "hermes proxy status")
    for name in sorted(UPSTREAMS):
        found = upstream(name, profile)
        if not found.ready():
            print(f"  [{name:8s}] {found.display} — not logged in")
            continue
        try:
            bearer = found.bearer()
        except Unready as error:
            print(f"  [{name:8s}] {found.display} — credentials need attention ({error})")
            continue
        expires = f" (bearer expires {bearer.expires_at})" if bearer.expires_at else ""
        print(f"  [{name:8s}] {found.display} — ready{expires}")
    print("\nStart the proxy with: hermes proxy start [--provider <name>]")
    return 0


def start(ctx: Context[Start]) -> int:
    args = ctx.args
    profile = _profile(ctx, "hermes proxy start")
    try:
        chosen = upstream(args.provider or "nous", profile)
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    if not chosen.ready():
        print(f"Not logged into {chosen.display}. Run `{chosen.sign_in}` first.", file=sys.stderr)
        return 2
    host, port = args.host or server.DEFAULT_HOST, args.port or server.DEFAULT_PORT
    print(f"Starting Hermes proxy for {chosen.display}\n"
          f"  Listening on:  http://{_url_host(host)}:{port}/v1\n"
          "  Forwarding to: (resolved per-request from your subscription)\n"
          "  Use any bearer token in the client — the proxy attaches your real credential.\n"
          "\n"
          "Press Ctrl+C to stop.", file=sys.stderr)
    try:
        asyncio.run(server.serve(chosen, host, port))
    except KeyboardInterrupt:          # where the loop cannot take the signal itself (Windows)
        print("\nproxy: stopped", file=sys.stderr)
    except OSError as error:
        print(f"proxy: failed to bind {host}:{port}: {error}", file=sys.stderr)
        return 1
    return 0
