"""Manage the profile's webhook routes. Use the gateway's own platform settings for all URLs."""

import hashlib
import hmac
import http.client
import re
import secrets
import shlex
import time
import urllib.request
from datetime import datetime
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.cli.entry import placeholders
from hermes.core.home import ProfileId, ProfileState, ProfileStore
from hermes.core.json import JsonMapping, JsonObject, JsonValue, as_object, as_str, as_strings
from hermes.core.redact import mask_secret
from hermes.core.scalars import parse_int
from hermes.gateway.config import platform_settings
from hermes.gateway.platforms import BY_NAME
from hermes.store import webhook_routes as webhooks
from hermes.tools.scheduling.jobs import AmbiguousReference, Store, StoreError

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.webhook import Probe, Remove, Subscribe
    from hermes.core.home import Home

_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")
DEFAULT_TEST_PAYLOAD = '{"test": true, "event_type": "test", "message": "Hello from hermes webhook test"}'

SETUP_HINT = """
  Webhook platform is not enabled. To set it up:

  1. Run the gateway setup wizard:
     hermes gateway setup

  2. Or manually add to {home}/config.yaml:
     platforms:
       webhook:
         enabled: true
         extra:
           port: 8644
           secret: "your-global-hmac-secret"

  3. Or set environment variables in {home}/.env:
     WEBHOOK_ENABLED=true
     WEBHOOK_PORT=8644
     WEBHOOK_SECRET=your-global-secret

  Then start the gateway: hermes gateway run
"""
# Chat platforms a route may deliver to besides `log` and `github_comment`: main's built-in targets, and
# the platforms that left core for catalog plugins (a route saved while core shipped one stays valid).
CHAT_TARGETS = frozenset({"telegram", "discord", "slack", "signal", "sms", "whatsapp", "matrix", "mattermost", "email",
                          "bluebubbles", "qqbot", "dingtalk", "feishu", "homeassistant", "wecom", "wecom_callback",
                          "weixin", "yuanbao"})
_REPAIR_TEXT = (("prompt", "--prompt"), ("description", "--description"), ("script", "--script"),
                ("cron_job", "--cron-job"))


def usage(ctx: Context) -> int:
    print("Usage: hermes webhook {subscribe|list|remove|test}")
    print("Run 'hermes webhook --help' for details.")
    return 0


def _base_url(ctx: Context[object], command: str) -> str | None:
    seen = effective.secrets(ctx)
    config = effective.config(ctx, f"hermes webhook {command}", seen)
    spec = BY_NAME["webhook"]
    settings = platform_settings(config.data, config.user, seen, spec.name, spec.env, spec.env_prefix,
                                 requires=spec.requires)
    if settings is None:
        print(SETUP_HINT.format(home=placeholders(ctx.home, ctx.environ)["home"]))
        return None
    host = str(settings.extra.get("host") or "")
    shown = "localhost" if host in ("", "0.0.0.0", "::") else host
    if ":" in shown and not shown.startswith("["):
        shown = f"[{shown}]"
    port = parse_int(settings.env("WEBHOOK_PORT") or settings.extra.get("port"), 8644, lo=0, hi=65535)
    return f"http://{shown}:{port}"


def _url(base: str, name: str, route: JsonMapping) -> str:
    profile = route.get("profile", "default")
    prefix = f"/p/{profile}" if profile != "default" else ""
    return f"{base}{prefix}/webhooks/{name}"


def _valid_target(target: object) -> bool:
    return isinstance(target, str) and (target in ("log", "github_comment") or target in CHAT_TARGETS)


def list_routes(ctx: Context) -> int:
    base = _base_url(ctx, "list")
    if base is None:
        return 1
    routes = webhooks.read(ctx.home.path)
    if not routes:
        print("  No dynamic webhook subscriptions.")
        print("  Create one with: hermes webhook subscribe <name>")
        return 0
    print(f"\n  {len(routes)} webhook subscription(s):\n")
    for name, route in routes.items():
        _show(name, as_object(route) or {}, base)
    return 0


def _show(name: str, route: JsonMapping, base: str) -> None:
    events = ", ".join(as_strings(route.get("events")) or ()) or "(all)"
    target = route.get("deliver", "log")
    valid = _valid_target(target)
    deliver = f"{target}" if valid else f"{target} (INVALID)"
    if route.get("deliver_only"):
        deliver += " (direct — no agent)"
    if route.get("cron_job"):
        deliver = f"cron job '{route['cron_job']}'"
    profile = route.get("profile", "default")
    print(f"  ◆ {name}")
    if description := route.get("description", ""):
        print(f"    {description}")
    print(f"    URL:     {_url(base, name, route)}")
    print(f"    Profile: {profile}")
    print(f"    Events:  {events}")
    print(f"    Deliver: {deliver}")
    if not valid:
        print(f"    Fix:     {_repair(name, route)}")
        print("             (subscribe replaces the whole route; adjust the platform and chat ID as needed)")
    if route.get("script"):
        print(f"    Script:  {route['script']}")
    print()


def _repair(name: str, route: JsonMapping) -> str:
    """A `subscribe` line that fixes the target and resupplies the route's other saved options
    (subscribe replaces the whole route; secret, signature and profile are kept on update)."""
    parts = ["hermes", "webhook", "subscribe", name, "--deliver", "telegram", "--deliver-chat-id", "<CHAT_ID>"]
    for key, flag in _REPAIR_TEXT:
        if value := as_str(route.get(key)):
            parts += [flag, shlex.quote(value)]
    for key, flag in (("events", "--events"), ("skills", "--skills")):
        if items := as_strings(route.get(key)):
            parts += [flag, shlex.quote(",".join(items))]
    parts += [flag for key, flag in (("deliver_only", "--deliver-only"), ("mirror_to_session", "--mirror-to-session"))
              if route.get(key) is True]
    return " ".join(parts)


def remove_route(ctx: Context[Remove]) -> int:
    if _base_url(ctx, "remove") is None:
        return 1
    name = ctx.args.name.strip().lower()
    try:
        removed = webhooks.remove(ctx.home.path, name)
    except (ValueError, OSError) as error:
        print(f"Error: {error}")
        return 1
    if not removed:
        print(f"  No subscription named '{name}'.")
        print("  Note: Static routes from config.yaml cannot be removed here.")
        return 0
    print(f"  Removed webhook subscription: {name}")
    return 0


def subscribe_route(ctx: Context[Subscribe]) -> int:
    base = _base_url(ctx, "subscribe")
    if base is None:
        return 1
    name = ctx.args.name.strip().lower().replace(" ", "-")
    snapshot = webhooks.read(ctx.home.path)
    try:
        route = _route(ctx.args, ctx.home, name, snapshot)
        webhooks.replace(ctx.home.path, name, route, snapshot)
    except (ValueError, OSError, AmbiguousReference, StoreError) as error:
        print(f"Error: {error}")
        return 1
    _created(name, route, base, placeholders(ctx.home, ctx.environ)["home"], updated=name in snapshot)
    return 0


def _route(args: Subscribe, home: Home, name: str, snapshot: JsonMapping) -> JsonObject:
    if not _NAME.fullmatch(name):
        raise ValueError(f"Invalid name '{name}'. Use lowercase alphanumeric with hyphens/underscores.")
    deliver = args.deliver or "log"
    if not _valid_target(deliver):
        raise ValueError(f"Unknown delivery target '{deliver}'. Use a platform name such as 'telegram'; "
                         "pass its chat ID separately with --deliver-chat-id.")
    previous = as_object(snapshot.get(name)) or {}
    old_profile = previous.get("profile", "default")
    profile = ProfileId.parse(args.route_profile if args.route_profile is not None else old_profile)
    profiles = ProfileStore(home.root)
    if (args.route_profile is not None or args.cron_job) and profiles.state(profile) is not ProfileState.LIVE:
        raise ValueError(f"Profile '{profile}' does not exist.")
    secret = as_str(previous.get("secret"))
    if name in snapshot and profile.name != old_profile:
        if args.secret and args.secret == secret:
            raise ValueError("Rebinding a webhook route requires a new HMAC secret. "
                             "Omit --secret to generate one automatically, or provide a different secret.")
        secret = None
    route: JsonObject = {
        "description": args.description or f"Agent-created subscription: {name}",
        "events": [item.strip() for item in args.events.split(",")] if args.events else [],
        "secret": args.secret or secret or secrets.token_urlsafe(32),
        "prompt": args.prompt,
        "skills": [item.strip() for item in args.skills.split(",")] if args.skills else [],
        "deliver": deliver,
        "profile": profile.name,
    }
    # Retain even an invalid pin. Omitting it would make the receiver accept every scheme.
    if args.signature or name not in snapshot:
        route["signature"] = args.signature or "generic"
    elif "signature" in previous:
        route["signature"] = previous["signature"]
    route["created_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if args.deliver_only:
        if args.cron_job:
            raise ValueError("--deliver-only and --cron-job are mutually exclusive. --deliver-only pushes the rendered "
                             "template as a message; --cron-job fires an existing cron job (which handles its own "
                             "delivery).")
        if deliver == "log":
            raise ValueError("--deliver-only requires --deliver to be a real target (telegram, discord, slack, "
                             "github_comment, etc.) — not 'log'.")
        route["deliver_only"] = True
    if args.mirror_to_session:
        route["mirror_to_session"] = True
    if reference := args.cron_job.strip():
        # An unprefixed route runs in the gateway's own home, even if launched with -p.
        target = home if profile.is_default else profiles.home(profile)
        job = Store(target, datetime.now).read().resolve(reference)
        if not job or not as_str(job.get("id")):
            raise ValueError(f"no cron job matches '{reference}'. List jobs with: hermes cron list")
        route["cron_job"] = job["id"]
    if script := args.script.strip():
        route["script"] = script
    if args.deliver_chat_id:
        route["deliver_extra"] = {"chat_id": args.deliver_chat_id}
    return route


def _created(name: str, route: JsonMapping, base: str, home: str, *, updated: bool) -> None:
    print(f"\n  {'Updated' if updated else 'Created'} webhook subscription: {name}")
    print(f"  URL:    {_url(base, name, route)}")
    print(f"  Profile: {route['profile']}")
    print(f"  Secret: {mask_secret(str(route['secret']))} (full value in {home}/{webhooks.FILE})")
    print(f"  Events: {', '.join(as_strings(route['events']) or ()) or '(all)'}")
    print(f"  Signature: {route.get('signature', 'any supported scheme (unpinned)')!s}")
    print(f"  Deliver: {route['deliver']}")
    if route.get("deliver_only"):
        print("  Mode: direct delivery (no agent, zero LLM cost)")
    if route.get("mirror_to_session"):
        print("  Replies: each delivery is mirrored into the target chat's session")
    if route.get("cron_job"):
        print(f"  Mode: cron-job trigger — fires job '{route['cron_job']}' on each event")
    if prompt := as_str(route.get("prompt")):
        preview = prompt[:80] + ("..." if len(prompt) > 80 else "")
        print(f"  {'Message' if route.get('deliver_only') else 'Prompt'}: {preview}")
    if route.get("script"):
        print(f"  Script: {route['script']}")
    print("\n  Configure your service to POST to the URL above.")
    print("  Use the route's stored secret for HMAC-SHA256 signature validation.")
    print("  The gateway must be running to receive events (hermes gateway run).\n")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A GitLab request carries the token itself. Never forward it to a redirect target."""

    def redirect_request(self, req: object, fp: object, code: int, msg: str, headers: object,
                         newurl: str) -> None:
        return None


def test_route(ctx: Context[Probe]) -> int:
    base = _base_url(ctx, "test")
    if base is None:
        return 1
    name = ctx.args.name.strip().lower()
    route = as_object(webhooks.read(ctx.home.path).get(name))
    if route is None:
        print(f"  No subscription named '{name}'.")
        return 0
    url = _url(base, name, route)
    body = (ctx.args.payload or DEFAULT_TEST_PAYLOAD).encode()
    secret = as_str(route.get("secret")) or ""
    headers = {"Content-Type": "application/json", **_signed(route.get("signature"), secret, body)}
    print(f"  Sending test POST to {url}")
    try:
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
        with opener.open(request, timeout=10) as answer:
            print(f"  Response ({answer.status}): {answer.read().decode()}")
    except (OSError, ValueError, http.client.HTTPException) as error:
        message = str(error).replace(secret, "[REDACTED]") if secret else str(error)
        print(f"  Error: {message}")
        print("  Is the gateway running? (hermes gateway run)")
    return 0


def _signed(scheme: JsonValue, secret: str, body: bytes) -> dict[str, str]:
    if scheme == "gitlab":
        return {"X-Gitlab-Token": secret, "X-Gitlab-Event": "test"}
    if scheme in ("github", "linear"):
        mac = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        if scheme == "github":
            return {"X-Hub-Signature-256": "sha256=" + mac, "X-GitHub-Event": "test"}
        return {"Linear-Signature": mac}
    stamp = str(int(time.time()))
    mac = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {"X-Webhook-Signature-V2": mac, "X-Webhook-Timestamp": stamp}
