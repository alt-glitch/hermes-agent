"""`hermes webhook list`: the dynamic routes in `<home>/webhook_subscriptions.json`, read lock-free
(writers publish by atomic rename, so a reader sees one whole file and a read-only home works).

The routes only receive anything while the gateway serves the webhook platform, so with it off the
command says how to turn it on and exits 1. "On" is decided as the gateway decides it
(`hermes.gateway.config.platform_settings`), and the URLs use the host and port it would bind.
Every route in the file is listed, also one the gateway would skip (it says why in its log).
"""

import json
import shlex
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from hermes.cli.context import Context
    from hermes.gateway.config import PlatformSettings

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
SUBSCRIPTIONS = "webhook_subscriptions.json"
# Chat platforms a route may deliver to besides `log` and `github_comment`: main's built-in targets, and
# the platforms that left core for catalog plugins (a route saved while core shipped one stays valid).
CHAT_TARGETS = frozenset({"telegram", "discord", "slack", "signal", "sms", "whatsapp", "matrix", "mattermost", "email",
                          "bluebubbles", "qqbot", "dingtalk", "feishu", "homeassistant", "wecom", "wecom_callback",
                          "weixin", "yuanbao"})
_REPAIR_TEXT = (("prompt", "--prompt"), ("description", "--description"), ("script", "--script"),
                ("cron_job", "--cron-job"))


def usage(ctx: Context) -> int:
    """`hermes webhook` without a subcommand: `main`'s two lines, exit 0."""
    print("Usage: hermes webhook {subscribe|list|remove|test}")
    print("Run 'hermes webhook --help' for details.")
    return 0


def list_routes(ctx: Context) -> int:
    from hermes.cli.commands.config import effective
    from hermes.cli.entry import placeholders
    from hermes.gateway.config import platform_settings
    from hermes.gateway.platforms import BY_NAME

    seen = effective.secrets(ctx)
    config = effective.config(ctx, "hermes webhook list", seen)
    spec = BY_NAME["webhook"]
    settings = platform_settings(config.data, config.user, seen, spec.name, spec.env, spec.env_prefix,
                                 requires=spec.requires)
    if settings is None:
        print(SETUP_HINT.format(home=placeholders(ctx.home, ctx.environ)["home"]))
        return 1
    routes = _read(ctx.home.path / SUBSCRIPTIONS)
    if not routes:
        print("  No dynamic webhook subscriptions.")
        print("  Create one with: hermes webhook subscribe <name>")
        return 0
    base = _base_url(settings)
    print(f"\n  {len(routes)} webhook subscription(s):\n")
    for name, route in routes.items():
        _show(name, route, base)
    return 0


def remove_route(ctx: Context) -> int:
    """`hermes webhook remove NAME`: drop one dynamic route under the subscriptions lock (`main`'s words)."""
    from hermes.services import webhooks

    if (code := _off(ctx, "hermes webhook remove")) is not None:
        return code
    name = str(ctx.args.name).strip().lower()
    if not webhooks.remove(ctx.home.path, name):
        print(f"  No subscription named '{name}'.")
        print("  Note: Static routes from config.yaml cannot be removed here.")
        return 0
    print(f"  Removed webhook subscription: {name}")
    return 0


def _off(ctx: Context, command: str) -> int | None:
    """The setup hint and exit 1 while the gateway would not serve the webhook platform."""
    from hermes.cli.commands.config import effective
    from hermes.cli.entry import placeholders
    from hermes.gateway.config import platform_settings
    from hermes.gateway.platforms import BY_NAME

    seen = effective.secrets(ctx)
    config = effective.config(ctx, command, seen)
    spec = BY_NAME["webhook"]
    if platform_settings(config.data, config.user, seen, spec.name, spec.env, spec.env_prefix) is None:
        print(SETUP_HINT.format(home=placeholders(ctx.home, ctx.environ)["home"]))
        return 1
    return None


def _read(path: Path) -> dict[str, Any]:
    """The file's routes; an unreadable or malformed file reads as none."""
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _base_url(settings: PlatformSettings) -> str:
    from hermes.core.scalars import parse_int

    host = str(settings.extra.get("host") or "")
    shown = "localhost" if host in ("", "0.0.0.0", "::") else host
    if ":" in shown and not shown.startswith("["):
        shown = f"[{shown}]"
    port = parse_int(settings.env("WEBHOOK_PORT") or settings.extra.get("port"), 8644, lo=0, hi=65535)
    return f"http://{shown}:{port}"


def _show(name: str, route: Any, base: str) -> None:
    route = route if isinstance(route, dict) else {}
    events = ", ".join(map(str, route.get("events") or ())) or "(all)"
    target = route.get("deliver", "log")
    valid = isinstance(target, str) and (target in ("log", "github_comment") or target in CHAT_TARGETS)
    deliver = f"{target}" if valid else f"{target} (INVALID)"
    if route.get("deliver_only"):
        deliver += " (direct — no agent)"
    if route.get("cron_job"):
        deliver = f"cron job '{route['cron_job']}'"
    profile = route.get("profile", "default")
    print(f"  ◆ {name}")
    if description := route.get("description", ""):
        print(f"    {description}")
    print(f"    URL:     {base}{f'/p/{profile}' if profile != 'default' else ''}/webhooks/{name}")
    print(f"    Profile: {profile}")
    print(f"    Events:  {events}")
    print(f"    Deliver: {deliver}")
    if not valid:
        print(f"    Fix:     {_repair(name, route)}")
        print("             (subscribe replaces the whole route; adjust the platform and chat ID as needed)")
    if route.get("script"):
        print(f"    Script:  {route['script']}")
    print()


def _repair(name: str, route: Mapping[str, Any]) -> str:
    """A `subscribe` line that fixes the target and resupplies the route's other saved options
    (subscribe replaces the whole route; secret, signature and profile are kept on update)."""
    parts = ["hermes", "webhook", "subscribe", name, "--deliver", "telegram", "--deliver-chat-id", "<CHAT_ID>"]
    for key, flag in _REPAIR_TEXT:
        if isinstance(route.get(key), str) and route[key]:
            parts += [flag, shlex.quote(route[key])]
    for key, flag in (("events", "--events"), ("skills", "--skills")):
        if isinstance(route.get(key), list) and route[key]:
            parts += [flag, shlex.quote(",".join(map(str, route[key])))]
    parts += [flag for key, flag in (("deliver_only", "--deliver-only"), ("mirror_to_session", "--mirror-to-session"))
              if route.get(key) is True]
    return " ".join(parts)


_NAME = __import__("re").compile(r"^[a-z0-9][a-z0-9_-]*$")
DEFAULT_TEST_PAYLOAD = '{"test": true, "event_type": "test", "message": "Hello from hermes webhook test"}'


class _Missing:
    """No route by that name (distinct from a route whose value is null)."""


MISSING = _Missing()


def subscribe_route(ctx: Context) -> int:
    """`hermes webhook subscribe NAME`: create or replace one dynamic route (`main`'s fields, order and words)."""
    if (code := _off(ctx, "hermes webhook subscribe")) is not None:
        return code
    built = _route(ctx)
    if isinstance(built, str):
        print(built)
        return 1
    name, route, expected, profile = built
    from hermes.services import webhooks

    def replace(routes: dict[str, Any]) -> dict[str, Any] | None:
        current = routes.get(name, MISSING)
        if (current is MISSING) != (expected is MISSING) or (expected is not MISSING and current != expected):
            return None
        kept_off = isinstance(current, dict) and current.get("enabled") is False
        published = {**route, "enabled": False} if kept_off else route
        routes[name] = published
        return published

    published = webhooks.change(ctx.home.path, replace)
    if published is None:
        print(f"Error: Webhook subscription '{name}' changed concurrently; retry the operation.")
        return 1
    _created(ctx, name, published, profile, updated=expected is not MISSING)
    return 0


def _route(ctx: Context) -> tuple[str, dict[str, Any], Any, str] | str:
    """(name, route, the route it replaces or MISSING, profile), or the error line `main` prints."""
    import secrets
    import time

    from hermes.services import webhooks

    args = ctx.args
    name = str(args.name).strip().lower().replace(" ", "-")
    deliver = str(args.deliver or "log")
    if not _NAME.match(name):
        return f"Error: Invalid name '{name}'. Use lowercase alphanumeric with hyphens/underscores."
    if deliver not in ("log", "github_comment") and deliver not in CHAT_TARGETS:
        return (f"Error: Unknown delivery target '{deliver}'. Use a platform name such as 'telegram'; "
                "pass its chat ID separately with --deliver-chat-id.")
    expected = webhooks.read(ctx.home.path).get(name, MISSING)
    existing = expected if isinstance(expected, dict) else {}
    profile = _route_profile(ctx, existing)
    if profile.startswith("Error:"):
        return profile
    changed = expected is not MISSING and profile != existing.get("profile", "default")
    if changed and args.secret and args.secret == existing.get("secret"):
        return ("Error: Rebinding a webhook route requires a new HMAC secret. "
                "Omit --secret to generate one automatically, or provide a different secret.")
    secret = args.secret or (None if changed else existing.get("secret")) or secrets.token_urlsafe(32)
    signature = args.signature or (None if expected is not MISSING else "generic")
    pinned = {"signature": signature} if signature else (
        {"signature": existing["signature"]} if "signature" in existing else {})
    route: dict[str, Any] = {
        "description": args.description or f"Agent-created subscription: {name}",
        "events": [e.strip() for e in args.events.split(",")] if args.events else [],
        "secret": secret,
        "prompt": args.prompt or "",
        "skills": [s.strip() for s in args.skills.split(",")] if args.skills else [],
        "deliver": deliver,
        "profile": profile,
        **pinned,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    cron_job = (args.cron_job or "").strip()
    if args.deliver_only:
        if cron_job:
            return ("Error: --deliver-only and --cron-job are mutually exclusive. --deliver-only pushes the rendered "
                    "template as a message; --cron-job fires an existing cron job (which handles its own delivery).")
        if deliver == "log":
            return ("Error: --deliver-only requires --deliver to be a real target (telegram, discord, slack, "
                    "github_comment, etc.) — not 'log'.")
        route["deliver_only"] = True
    if args.mirror_to_session:
        route["mirror_to_session"] = True
    if cron_job:
        found = _cron_job(ctx, profile, cron_job)
        if isinstance(found, str):
            return found
        route["cron_job"] = found
    if script := (args.script or "").strip():
        route["script"] = script
    if args.deliver_chat_id:
        route["deliver_extra"] = {"chat_id": args.deliver_chat_id}
    return name, route, expected, profile


def _route_profile(ctx: Context, existing: Mapping[str, Any]) -> str:
    """The route's profile: `--route-profile` (which must exist), else the route's own, else `default`."""
    raw = ctx.args.route_profile
    if raw is None:
        return str(existing.get("profile", "default"))
    from hermes.core.home import ProfileId, ProfileState, ProfileStore

    try:
        profile = ProfileId.parse(str(raw).strip().lower())
    except ValueError as error:
        return f"Error: {error}"
    if not profile.is_default and ProfileStore(ctx.home.root).state(profile) is not ProfileState.LIVE:
        return f"Error: Profile '{profile.name}' does not exist."
    return profile.name


def _cron_job(ctx: Context, profile: str, reference: str) -> str:
    """The id of the route profile's cron job `reference` names, or `main`'s error line."""
    from datetime import datetime

    from hermes.core.home import Home, ProfileId, ProfileStore
    from hermes.cron.jobs import AmbiguousReference, Store

    home: Home = ProfileStore(ctx.home.root).home(ProfileId.parse(profile))
    try:
        job = Store(home, datetime.now).read().resolve(reference)
    except AmbiguousReference as error:
        return f"Error: {error}"
    if job is None:
        return f"Error: no cron job matches '{reference}'. List jobs with: hermes cron list"
    return str(job["id"])


def _created(ctx: Context, name: str, route: Mapping[str, Any], profile: str, *, updated: bool) -> None:
    from hermes.cli.entry import placeholders
    from hermes.core.redact import mask_secret

    base = _base_url_of(ctx)
    print(f"\n  {'Updated' if updated else 'Created'} webhook subscription: {name}")
    print(f"  URL:    {base}{f'/p/{profile}' if profile != 'default' else ''}/webhooks/{name}")
    print(f"  Profile: {profile}")
    home = placeholders(ctx.home, ctx.environ)["home"]
    print(f"  Secret: {mask_secret(str(route['secret']))} (full value in {home}/{SUBSCRIPTIONS})")
    print(f"  Events: {', '.join(route['events']) or '(all)'}")
    print(f"  Signature: {route.get('signature', 'any supported scheme (unpinned)')!s}")
    print(f"  Deliver: {route['deliver']}")
    if route.get("deliver_only"):
        print("  Mode: direct delivery (no agent, zero LLM cost)")
    if route.get("mirror_to_session"):
        print("  Replies: each delivery is mirrored into the target chat's session")
    if route.get("cron_job"):
        print(f"  Mode: cron-job trigger — fires job '{route['cron_job']}' on each event")
    if prompt := route.get("prompt"):
        preview = prompt[:80] + ("..." if len(prompt) > 80 else "")
        print(f"  {'Message' if route.get('deliver_only') else 'Prompt'}: {preview}")
    if route.get("script"):
        print(f"  Script: {route['script']}")
    print("\n  Configure your service to POST to the URL above.")
    print("  Use the route's stored secret for HMAC-SHA256 signature validation.")
    print("  The gateway must be running to receive events (hermes gateway run).\n")


def _base_url_of(ctx: Context) -> str:
    from hermes.cli.commands.config import effective
    from hermes.gateway.config import platform_settings
    from hermes.gateway.platforms import BY_NAME

    seen = effective.secrets(ctx)
    config = effective.config(ctx, "hermes webhook", seen)
    spec = BY_NAME["webhook"]
    settings = platform_settings(config.data, config.user, seen, spec.name, spec.env, spec.env_prefix)
    return _base_url(settings) if settings is not None else "http://localhost:8644"


def test_route(ctx: Context) -> int:
    """`hermes webhook test NAME`: POST a signed test payload to the route on the local gateway."""
    import urllib.request

    from hermes.services import webhooks

    if (code := _off(ctx, "hermes webhook test")) is not None:
        return code
    name = str(ctx.args.name).strip().lower()
    routes = webhooks.read(ctx.home.path)
    if name not in routes:
        print(f"  No subscription named '{name}'.")
        return 0
    found = routes[name]
    route: Mapping[str, Any] = found if isinstance(found, dict) else {}
    profile = route.get("profile", "default")
    url = f"{_base_url_of(ctx)}{f'/p/{profile}' if profile != 'default' else ''}/webhooks/{name}"
    payload = ctx.args.payload or DEFAULT_TEST_PAYLOAD
    body = payload.encode()
    secret = str(route.get("secret", ""))
    headers = {"Content-Type": "application/json", **signed(route.get("signature"), secret, body)}
    print(f"  Sending test POST to {url}")
    try:
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=10) as answer:
            print(f"  Response ({answer.status}): {answer.read().decode()}")
    except Exception as error:  # any failure is the user's to read, as `main` prints it
        print(f"  Error: {error}")
        print("  Is the gateway running? (hermes gateway run)")
    return 0


def signed(scheme: object, secret: str, body: bytes) -> dict[str, str]:
    """The headers the route's pinned provider would sign with; generic and unpinned get timestamped V2."""
    import hashlib
    import hmac
    import time

    mac = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if scheme == "github":
        return {"X-Hub-Signature-256": "sha256=" + mac, "X-GitHub-Event": "test"}
    if scheme == "linear":
        return {"Linear-Signature": mac}
    if scheme == "gitlab":
        return {"X-Gitlab-Token": secret, "X-Gitlab-Event": "test"}
    stamp = str(int(time.time()))
    v2 = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {"X-Webhook-Signature-V2": v2, "X-Webhook-Timestamp": stamp}
