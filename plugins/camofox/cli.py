"""`hermes camofox setup|status|signed-in|identity`: point Hermes at a camofox-browser server and check it.

Hermes never installs or starts the Camofox server; it only needs its URL.
"""

import argparse

from hermes_plugin import CliContext, Plugin

from .client import state
from .tools import signed_in

_SERVER_HELP = ("Server setup: https://github.com/jo-inc/camofox-browser  "
                "(native: npm install && npm start; Docker: docker run -p 9377:9377 -e CAMOFOX_PORT=9377 "
                "jo-inc/camofox-browser)")


def arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="camofox_command")
    setup = sub.add_parser("setup", help="Save CAMOFOX_URL (and an optional CAMOFOX_API_KEY) to this profile's .env")
    setup.add_argument("--url", help="Camofox server URL (default: prompt, http://localhost:9377)")
    sub.add_parser("status", help="Show the configured Camofox server and whether it answers")
    check = sub.add_parser("signed-in",
                           help="Check whether a site is still signed in for this profile's Camofox identity")
    check.add_argument("origin", help="Site to check (e.g., https://github.com or github.com)")
    check.add_argument("--user-id", help="Check this Camofox userId instead of the resolved profile identity")
    check.add_argument("--open-session", action="store_true",
                       help="Load the persisted profile first (opens an about:blank tab) when no session is active")
    identity = sub.add_parser("identity", help="Close the browser session of a scheduled agent (its cron job)")
    identity.add_argument("job", help="Cron job id (or cron:<job_id>): that job's Camofox session is closed")


def _identity_mode(plugin: Plugin) -> str:
    camofox = state(plugin)
    if camofox.override(None):
        return "external (CAMOFOX_USER_ID / browser.camofox.user_id)"
    mode = ("managed persistence (stable per-profile Camofox profile)" if plugin.settings["managed_persistence"]
            else "ephemeral (new Camofox profile per session)")
    if plugin.settings["durable_agent_identity"]:
        mode += "; scheduled agents get a profile of their own (durable_agent_identity)"
    return mode


def status(plugin: Plugin) -> int:
    camofox = state(plugin)
    url = camofox.url()
    if not url:
        print("CAMOFOX_URL is not set. Run: hermes camofox setup")
        print(_SERVER_HELP)
        return 1
    print(f"Camofox server: {url}")
    print(f"Identity:       {_identity_mode(plugin)}")
    if not camofox.available():
        print("Status:         not reachable. Start your server and check CAMOFOX_URL.")
        print(_SERVER_HELP)
        return 1
    print("Status:         reachable")
    if vnc := camofox.vnc():
        print(f"VNC:            {vnc}")
    return 0


def setup(ctx: CliContext, url: str | None) -> int:
    plugin = ctx.plugin
    print("Camofox is an externally managed server; Hermes does not install or start it.")
    if not url:
        if ctx.ui is None:
            print("No terminal to ask on: run `hermes camofox setup --url <server URL>`.")
            return 1
        url = ctx.ui.ask("Camofox server URL", default=state(plugin).url() or "http://localhost:9377")
        if url is None:
            return 1
    plugin.set_setting("url", url.rstrip("/"))
    key = ctx.ui.ask("Camofox API key (optional, Enter to skip)", secret=True) if ctx.ui is not None else None
    if key:
        plugin.set_setting("api_key", key)
    print("Saved to this profile's .env. Enable the tools with: hermes tools enable camofox")
    return status(plugin)


def identity(plugin: Plugin, job: str) -> int:
    key = job.strip() if job.strip().startswith("cron:") else f"cron:{job.strip()}"
    result = state(plugin).forget_agent(key)
    print(f"Agent:    {result['agent_key']}")
    print(f"Identity: {result['user_id']}")
    print(f"Server session closed: {'yes' if result['session_closed'] else 'no (server unreachable)'}")
    print("Profile:  left in place. The Camofox server owns the profile directory and has no")
    print("          endpoint that deletes one; to drop the cookies too, remove this userId's")
    print("          directory under its profile dir (CAMOFOX_PROFILE_DIR, default ~/.camofox/profiles).")
    return 0


def check_signed_in(plugin: Plugin, origin: str, user_id: str | None, open_session: bool) -> int:
    data = signed_in(plugin, origin, user_id=user_id, open_session=open_session)
    if data.get("error"):
        print(f"Signed-in check failed: {data['error']}")
        return 1
    print(f"Origin:    {data.get('origin')}")
    print(f"Identity:  {data.get('user_id')} ({data.get('identity_source')})")
    signed = data.get("signed_in")
    if signed is None:
        print("Signed in: unknown — no active Camofox session for this profile.")
        if note := data.get("note") or "":
            print(f"           {note}")
        return 0
    if signed:
        detail = f"{data.get('active_cookie_count')} cookie(s) for this origin"
        if data.get("earliest_expiry"):
            detail += f", earliest expiry {data['earliest_expiry']}"
            if data.get("earliest_expiry_cookie"):
                detail += f" (cookie {data['earliest_expiry_cookie']})"
        print(f"Signed in: yes — {detail}")
    else:
        print("Signed in: no — no live cookies for this origin (or all have expired).")
    if data.get("expired_count"):
        print(f"Expired:   {data['expired_count']} cookie(s) for this origin have expired")
    names = ", ".join(data.get("cookie_names") or []) or "(none)"
    print(f"Cookie names: {names} (values are never shown)")
    return 0


def run(args: argparse.Namespace, ctx: CliContext) -> int:
    command = getattr(args, "camofox_command", None)
    if command == "setup":
        return setup(ctx, getattr(args, "url", None))
    if command == "signed-in":
        return check_signed_in(ctx.plugin, getattr(args, "origin", ""), getattr(args, "user_id", None),
                               bool(getattr(args, "open_session", False)))
    if command == "identity":
        return identity(ctx.plugin, getattr(args, "job", ""))
    return status(ctx.plugin)
