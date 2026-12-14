"""Microsoft Graph change notifications: Graph tells the agent that something changed in Microsoft 365.

Configured by the `msgraph_webhook` block or `MSGRAPH_WEBHOOK_ENABLED`, `MSGRAPH_WEBHOOK_PORT` /
`port` (8646), `MSGRAPH_WEBHOOK_CLIENT_STATE` / `client_state` (the shared secret Graph echoes; required),
`MSGRAPH_WEBHOOK_ACCEPTED_RESOURCES` / `accepted_resources` (resource paths, a trailing `*` matches below;
empty accepts all), `MSGRAPH_WEBHOOK_ALLOWED_SOURCE_CIDRS` / `allowed_source_cidrs` (required unless bound
to loopback), and the block's `host` (every interface), `webhook_path` (`/msgraph/webhook`),
`health_path` (`/health`), `max_body_bytes` (1 MiB) and `prompt` (a template over `notification`,
`resource`, `change_type`, `subscription_id`).

In: `GET <path>?validationToken=...` echoes the token as text/plain (Graph's subscription handshake; a
bare GET is 400). `POST <path>` takes Graph's `{"value": [...]}` batch: each notification for an
accepted resource whose `clientState` matches (constant time) becomes one message in the chat
`msgraph:<subscriptionId>` from `msgraph`, its id `id:<notification id>` (else `sha1:` of its JSON, so a
redelivery is the same message), handed to the sink before the answer: 202 when anything was taken,
403 when every item failed `clientState`, 400 otherwise (malformed, unknown resource); a request from
outside the allowed CIDRs is 403 before its body is read. Out: answers are written to the log only.
A profile that enabled `main`'s Teams meeting pipeline plugin (left out of this version) has its genuine
notifications acknowledged (202) and dropped instead (`PlatformSettings.drop_inbound`), as `main` did when the
pipeline could not run, so Graph neither retries nor feeds the agent a meeting's every change.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import socket
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_int
from hermes.gateway.adapter import Command, Fatal, Listener, Sink
from hermes.gateway.listener.server import Request, Response, serve_on
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    Inbound,
    MediaRef,
    Outbound,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.msgraph_webhook")

CAPS = AdapterCaps(max_len=4096)
_KEY = re.compile(r"\{([a-zA-Z0-9_.]+)\}")
type Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def _path(value: object, default: str) -> str:
    raw = str(value or "").strip() or default
    return raw if raw.startswith("/") else f"/{raw}"


def networks(raw: object) -> list[Network]:
    """The CIDR allowlist as users write it (a list or comma-separated text); bad entries are skipped."""
    chunks = raw.split(",") if isinstance(raw, str) else [str(c) for c in raw] if isinstance(raw, list | tuple) else []
    found: list[Network] = []
    for chunk in (c.strip() for c in chunks):
        if chunk:
            try:
                found.append(ipaddress.ip_network(chunk, strict=False))
            except ValueError:
                log.warning("[msgraph_webhook] Ignoring invalid allowed_source_cidrs entry: %r", chunk)
    return found


def public(host: str) -> bool:
    """Whether binding *host* exposes the listener beyond this machine (every interface does; a name
    that does not resolve is taken as public)."""
    if not host:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            resolved = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
        except OSError:
            return True
        return any(not ipaddress.ip_address(entry[4][0]).is_loopback for entry in resolved)
    mapped = getattr(address, "ipv4_mapped", None)
    return not (address.is_loopback or (mapped is not None and mapped.is_loopback))


def accepted(resource: str, patterns: Sequence[str]) -> bool:
    if not patterns:
        return True
    resource = resource.strip().strip("/")
    for pattern in (p.strip().strip("/") for p in patterns):
        prefix = pattern[:-1].rstrip("/") if pattern.endswith("*") else pattern
        if prefix and (resource == prefix or resource.startswith(f"{prefix}/")):
            return True
    return False


def genuine(notification: Mapping[str, Any], client_state: str) -> bool:
    """Whether a notification carries our `clientState` (compared in constant time)."""
    given = str(notification.get("clientState") or "").strip()
    return bool(given) and hmac.compare_digest(given.encode("utf-8", "surrogatepass"),
                                               client_state.encode("utf-8", "surrogatepass"))


def render(template: str, values: Mapping[str, Any]) -> str:
    def field(match: re.Match[str]) -> str:
        key = match.group(1)
        value: Any = values
        for part in key.split("."):
            if not isinstance(value, dict):
                return f"{{{key}}}"
            value = value.get(part, f"{{{key}}}")
        return json.dumps(value, sort_keys=True)[:2000] if isinstance(value, dict | list) else str(value)

    return _KEY.sub(field, template)


def inbound(notification: Mapping[str, Any], template: str) -> Inbound:
    """One accepted notification as the message the agent gets."""
    given = str(notification.get("id") or "").strip()
    digest = hashlib.sha1(json.dumps(notification, sort_keys=True).encode(), usedforsecurity=False).hexdigest()
    if template:
        text = render(template, {"notification": dict(notification), "resource": notification.get("resource", ""),
                                 "change_type": notification.get("changeType", ""),
                                 "subscription_id": notification.get("subscriptionId", "")})
    else:
        dumped = json.dumps(notification, indent=2, sort_keys=True)[:4000]
        text = f"Microsoft Graph change notification:\n\n```json\n{dumped}\n```"
    chat = ChatRef("msgraph_webhook", ids.chat_id(f"msgraph:{notification.get('subscriptionId', 'unknown')}"),
                   ChatType.WEBHOOK, name="msgraph/webhook")
    return Inbound(chat=chat, sender=Sender(ids.user_id("msgraph"), "Microsoft Graph"),
                   message_id=ids.platform_message_id(f"id:{given}" if given else f"sha1:{digest}"), text=text, at=0.0)


class MSGraphWebhookAdapter:
    listener: Listener | None = None   # set by `create` from the settings (run 3)
    caps = CAPS

    def __init__(self, *, host: str, port: int, path: str, health: str, client_state: str,
                 resources: Sequence[str], allowed: Sequence[Network], max_body: int, template: str) -> None:
        self.host, self.port, self.path, self.health = host, port, path, health
        self.client_state = client_state
        self.resources = tuple(resources)
        self.allowed = tuple(allowed)
        self.max_body = max_body
        self.template = template
        self.accepted = 0
        self.drop = ""     # why genuine notifications are acknowledged and dropped ("": they reach the agent)
        self._closed = asyncio.Event()

    async def connect(self) -> Identity:
        self._closed.clear()
        return Identity("msgraph_webhook", "Microsoft Graph")

    async def listen(self, sink: Sink) -> None:
        async def handle(request: Request) -> Response:
            return await self._handle(request, sink)

        server = await serve_on(self.listener, handle, self.host, self.port)
        log.info("[msgraph_webhook] Listening on %s:%d%s", self.host or None, self.port, self.path)
        try:
            await self._closed.wait()
        finally:
            server.close()

    def _source_allowed(self, peer: str) -> bool:
        if not self.allowed:
            return True
        try:
            address = ipaddress.ip_address(peer)
        except ValueError:
            return False
        return any(address in network for network in self.allowed)

    async def _handle(self, request: Request, sink: Sink) -> Response:
        if request.path not in (self.path, self.health) or request.method not in ("GET", "POST") or \
                (request.path == self.health and request.method != "GET"):
            return Response(404)
        if not self._source_allowed(request.peer):
            return Response(403)
        if request.path == self.health and request.path != self.path:
            return Response.json(200, {"status": "ok", "platform": "msgraph_webhook", "webhook_path": self.path,
                                       "accepted": self.accepted, "duplicates": 0})
        token = request.query.get("validationToken", "")
        if token:
            return Response(200, token.encode(), (("Content-Type", "text/plain; charset=utf-8"),))
        if request.method == "GET":
            return Response(400)
        if len(request.body) > self.max_body:
            return Response(413)
        try:
            body = json.loads(request.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return Response(400)
        batch = body.get("value") if isinstance(body, dict) else None
        if not isinstance(batch, list):
            return Response(400)
        return await self._batch(batch, sink)

    async def _batch(self, batch: list[Any], sink: Sink) -> Response:
        taken = forged = other = 0
        for item in batch:
            if not isinstance(item, dict) or not accepted(str(item.get("resource") or ""), self.resources):
                other += 1
                continue
            if not genuine(item, self.client_state):
                forged += 1
                continue
            if self.drop:   # its consumer is not in this version: acknowledged, so Graph does not retry
                log.debug("[msgraph_webhook] Dropping notification %s: %s", item.get("id"), self.drop)
                taken += 1
                continue
            try:
                await sink(inbound(item, self.template))
            except Exception:
                log.exception("[msgraph_webhook] Notification admission failed")
                return Response(503)
            taken += 1
        self.accepted += taken
        if taken:
            return Response(202)
        return Response(403 if forged and not other else 400)

    # --- out -----------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        log.info("[msgraph_webhook] Response for %s (%d chars)", out.target.chat.chat_id, len(out.text))
        log.debug("[msgraph_webhook] Response text for %s: %s", out.target.chat.chat_id, out.text)
        return SendResult.ok(None)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("no edits")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise LookupError("Graph notifications carry no files")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()


def create(settings: PlatformSettings, home: Home) -> MSGraphWebhookAdapter:
    extra = settings.extra
    state = (settings.env("MSGRAPH_WEBHOOK_CLIENT_STATE") or str(extra.get("client_state") or "")).strip()
    if not state:
        raise Fatal("[msgraph_webhook] Refusing to start without extra.client_state configured")
    host = str(extra.get("host") or "")
    raw_cidrs = settings.env("MSGRAPH_WEBHOOK_ALLOWED_SOURCE_CIDRS") or extra.get("allowed_source_cidrs")
    allowed = networks(raw_cidrs)
    if public(host) and not allowed:
        raise Fatal(f"[msgraph_webhook] Refusing to start: binding to {host or None} requires "
                    "extra.allowed_source_cidrs. Configure the Microsoft Graph source CIDRs or bind to loopback "
                    "(127.0.0.1/::1) behind a tunnel or reverse proxy.")
    raw_resources = settings.env("MSGRAPH_WEBHOOK_ACCEPTED_RESOURCES")
    resources = [r.strip() for r in raw_resources.split(",")] if raw_resources else \
        [str(r).strip() for r in extra.get("accepted_resources") or ()]
    adapter = MSGraphWebhookAdapter(
        host=host, port=parse_int(settings.env("MSGRAPH_WEBHOOK_PORT") or extra.get("port"), 8646, lo=0, hi=65535),
        path=_path(extra.get("webhook_path"), "/msgraph/webhook"), health=_path(extra.get("health_path"), "/health"),
        client_state=state, resources=[r for r in resources if r], allowed=allowed,
        max_body=max(1, parse_int(extra.get("max_body_bytes"), 1 << 20)), template=str(extra.get("prompt") or ""))
    adapter.listener = settings.listener
    adapter.drop = settings.drop_inbound
    return adapter
