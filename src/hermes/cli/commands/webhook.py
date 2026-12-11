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

from hermes.cli.table.webhook import WebhookRemove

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


def list_routes(ctx: Context[object]) -> int:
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


def remove_route(ctx: Context[WebhookRemove]) -> int:
    """`hermes webhook remove NAME`: drop one dynamic route under the subscriptions lock (`main`'s words)."""
    from hermes.services import webhooks

    if (code := _off(ctx, "hermes webhook remove")) is not None:
        return code
    name = ctx.args.name.strip().lower()
    if not webhooks.remove(ctx.home.path, name):
        print(f"  No subscription named '{name}'.")
        print("  Note: Static routes from config.yaml cannot be removed here.")
        return 0
    print(f"  Removed webhook subscription: {name}")
    return 0


def _off(ctx: Context[object], command: str) -> int | None:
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
