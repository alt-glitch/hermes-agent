"""The Webhooks page's verbs over the profile's subscription store, as main's /api/webhooks routes answer
(hermes_cli/web_routers/ops.py). The receiver's switch is config (`platforms.webhook.enabled`, written with
`config.set`, then `gateway.restart`); a subscription change needs no restart (the receiver reloads the file)."""

import re
import secrets
import time
from typing import TYPE_CHECKING

from hermes.core.json import JsonMapping, JsonObject, JsonValue, as_object, as_str, as_strings
from hermes.rpc import methods as m
from hermes.rpc import webhook_types as wt
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers
from hermes.store import webhook_routes

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*")


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.WEBHOOKS_LIST)(listing)
    handlers.add(m.WEBHOOKS_CREATE)(create)
    handlers.add(m.WEBHOOKS_DELETE)(delete)
    handlers.add(m.WEBHOOKS_SET_ENABLED)(set_enabled)


def _receiver(call: Call[Services]) -> tuple[bool, str]:
    """Whether the receiver is switched on, and its base URL, from the profile's config as main's dashboard reads
    them (`_is_webhook_enabled`, `_get_webhook_base_url`)."""
    platforms = as_object(config_files.read(call.services.home).merged.get("platforms")) or {}
    platform = as_object(platforms.get("webhook")) or {}
    extra = as_object(platform.get("extra")) or {}
    host = extra.get("host")
    shown = "localhost" if not host or host in ("0.0.0.0", "::") else str(host)
    if ":" in shown and not shown.startswith("["):
        shown = f"[{shown}]"
    return bool(platform.get("enabled")), f"http://{shown}:{extra.get('port', 8644)}"


def _route(name: str, route: JsonMapping, base: str) -> wt.WebhookRoute:
    signature = route.get("signature")
    created = route.get("created_at")
    return wt.WebhookRoute(
        name=name, description=as_str(route.get("description")) or "", events=as_strings(route.get("events")) or (),
        deliver=as_str(route.get("deliver")) or "log", deliver_only=bool(route.get("deliver_only")),
        prompt=as_str(route.get("prompt")) or "", script=as_str(route.get("script")) or "",
        skills=as_strings(route.get("skills")) or (), created_at=created if isinstance(created, str) else None,
        url=f"{base}/webhooks/{name}", signature=signature if isinstance(signature, str) else None,
        secret_set=bool(route.get("secret")),
        enabled=route.get("enabled", True) is not False)   # only an explicit false turns a route off


def listing(call: Call[Services], params: m.Empty) -> wt.Webhooks:
    enabled, base = _receiver(call)
    routes = webhook_routes.read(call.services.home.path)
    return wt.Webhooks(enabled=enabled, base_url=base, subscriptions=tuple(
        _route(name, route, base) for name, value in routes.items() if (route := as_object(value)) is not None))


def _signature(requested: wt.WebhookSignature | None, expected: JsonValue | None) -> JsonObject:
    """main #84265: a new route is pinned to `generic`; an omitted pick keeps the stored pin verbatim."""
    if requested is not None:
        return {"signature": requested}
    if not isinstance(expected, dict):
        return {"signature": "generic"}
    return {"signature": expected["signature"]} if "signature" in expected else {}


def create(call: Call[Services], params: wt.CreateWebhook) -> wt.CreatedWebhook:
    enabled, base = _receiver(call)
    if not enabled:
        raise Fail("conflict", "Webhook platform is not enabled. Enable it from the Webhooks page first.")
    name = params.name.strip().lower().replace(" ", "-")
    if not _NAME.fullmatch(name):
        raise Fail("invalid_params", "Invalid name. Use lowercase alphanumeric with hyphens/underscores.",
                   path="$.name")
    if params.deliver_only and params.deliver == "log":
        raise Fail("invalid_params", "Direct delivery requires a real target (telegram, discord, …), not 'log'.",
                   path="$.deliver_only")
    home = call.services.home.path
    snapshot = webhook_routes.read(home)
    secret = params.secret or secrets.token_urlsafe(32)
    route: JsonObject = {
        "description": params.description or f"Dashboard-created subscription: {name}",
        "events": [event.strip() for event in params.events if event.strip()],
        "secret": secret,
        "prompt": params.prompt,
        "skills": [skill.strip() for skill in params.skills if skill.strip()],
        "deliver": params.deliver or "log",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **_signature(params.signature, snapshot.get(name)),
    }
    if params.script.strip():
        route["script"] = params.script.strip()
    if params.deliver_only:
        route["deliver_only"] = True
    if params.deliver_chat_id:
        route["deliver_extra"] = {"chat_id": params.deliver_chat_id}
    try:
        webhook_routes.replace(home, name, route, snapshot)
    except webhook_routes.SubscriptionConflict as error:
        raise Fail("conflict", str(error)) from None
    return wt.CreatedWebhook(route=_route(name, route, base), secret=secret)


def delete(call: Call[Services], params: wt.WebhookRef) -> m.Ok:
    if not webhook_routes.remove(call.services.home.path, params.name):
        raise Fail("not_found", f"No subscription named '{params.name.strip().lower()}'")
    return m.Ok()


def set_enabled(call: Call[Services], params: wt.ToggleWebhook) -> m.Ok:
    """A disabled route stays on disk; the receiver answers its events 403 (main's PUT .../enabled)."""
    key = params.name.strip().lower()

    def toggle(routes: JsonObject) -> None:
        route = as_object(routes.get(key))
        if route is None:
            raise KeyError(key)
        routes[key] = {**route, "enabled": params.enabled}

    try:
        webhook_routes.change(call.services.home.path, toggle)
    except KeyError:
        raise Fail("not_found", f"No subscription named '{key}'") from None
    return m.Ok()
