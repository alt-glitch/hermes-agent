"""Send one request to an A2A peer. A credential belongs only to its configured origin."""

import http.client
import threading
import time
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

from hermes.core.json import JsonObject, as_array, as_object, as_str, as_strings, parse_object
from hermes.core.scalars import parse_int
from hermes.core.secret import Secret
from hermes.tools.a2a import signatures, wire
from hermes.tools.a2a.history import Logs
from hermes.tools.net import Blocked, Http, HttpError, TooLarge, UrlPolicy, held_secrets, url_carries_secret
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs.availability import section

UNREACHABLE = (OSError, http.client.HTTPException, TooLarge, ValueError, OverflowError)
_CARD = "/.well-known/agent-card.json"
_LEGACY = "/.well-known/agent.json"


@dataclass(frozen=True, slots=True)
class Peer:
    name: str
    url: str = field(repr=False)
    auth: str = "none"
    token: Secret = field(default_factory=lambda: Secret(""))
    capabilities: tuple[str, ...] = ()
    tenant: str = ""
    timeout: int = 120
    configured: bool = False

    def mask(self, text: str) -> str:
        return text.replace(self.token.reveal(), "[redacted]") if self.token else text


def configured(ctx: ToolContext) -> dict[str, Peer]:
    peers: dict[str, Peer] = {}
    for name, settings in section(ctx, "a2a_agents").items():
        row = as_object(settings)
        if not row:
            continue
        auth = as_object(row.get("auth")) or {}
        peers[name] = Peer(name, (as_str(row.get("url")) or "").strip().rstrip("/"),
                           as_str(auth.get("type")) or "none", Secret(as_str(auth.get("token")) or ""),
                           as_strings(row.get("capabilities")) or (), as_str(row.get("tenant")) or "",
                           parse_int(row.get("timeout"), 120, lo=1), configured=True)
    return peers


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
            or url_carries_secret(url)):
        raise ValueError("expected a credential-free HTTP(S) URL")
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


def public_url(url: str) -> str:
    try:
        _origin(url)
    except ValueError:
        return "(invalid or credentialed URL)"
    return urlsplit(url)._replace(query="", fragment="").geturl()


def _request(ctx: ToolContext, peer: Peer, url: str, *, body: JsonObject | None = None) -> JsonObject:
    ctx.cancel.check()
    origin = _origin(peer.url)
    target = _origin(url)
    if origin[0] == "https" and target[0] != "https":
        raise ValueError("refusing insecure peer interface")
    policy = UrlPolicy.from_settings(ctx.config, ctx.environ)
    headers: dict[str, str] = {}
    if target == origin:
        # Private peers are common. Explicitly configured origins and local development peers
        # keep the metadata floor. A card naming another host gets the ordinary URL policy.
        if peer.configured or target[1] in {"localhost", "127.0.0.1", "::1"}:
            policy = replace(policy, allow_private=True)
        if peer.auth == "bearer" and peer.token:
            headers["Authorization"] = f"Bearer {peer.token.reveal()}"
    client = Http(ctx.environ, policy=policy, cancel=ctx.cancel, timeout=peer.timeout)
    if body is None:
        response = client.get(url, headers=headers, redirects=0, timeout=min(peer.timeout, 30))
    else:
        headers["A2A-Version"] = wire.VERSION
        response = client.post(url, headers=headers, json_body=body, redirects=0)
    return parse_object(response.body)


def fetch(ctx: ToolContext, peer: Peer, *, optional: bool = False) -> JsonObject:
    try:
        try:
            card = _request(ctx, peer, peer.url + _CARD)
        except HttpError as error:
            if error.status != 404:
                raise
            card = _request(ctx, peer, peer.url + _LEGACY)
    except (HttpError, *UNREACHABLE):
        if not optional:
            raise
        card = None
    # Missing cards are also subject to the signature requirement, before any message is sent.
    signatures.verify(card, ctx.environ, ctx.cwd)
    return card or {}


def interfaces(card: JsonObject) -> list[JsonObject]:
    return [v for v in as_array(card.get("supportedInterfaces")) or [] if isinstance(v, dict)]


def endpoint(peer: Peer, card: JsonObject) -> tuple[str, str]:
    for iface in interfaces(card):
        url = as_str(iface.get("url"))
        if iface.get("protocolBinding") == "JSONRPC" and url:
            return url, as_str(iface.get("tenant")) or peer.tenant
    return as_str(card.get("url")) or peer.url, peer.tenant


@dataclass(frozen=True, slots=True)
class Reply:
    text: str
    context: str = ""
    state: str = ""
    failed: bool = False


def unpack(response: JsonObject, context: str) -> Reply:
    if "error" in response:
        error = as_object(response["error"]) or {}
        return Reply(str(error.get("message", response["error"])), failed=True)
    result = as_object(response.get("result"))
    if result is None:
        raise ValueError("missing result")
    payload = as_object(result.get("task")) or as_object(result.get("message")) or result
    status = as_object(payload.get("status")) or {}
    for artifact in as_array(payload.get("artifacts")) or []:
        if isinstance(artifact, dict) and (text := wire.text_of(artifact)):
            break
    else:
        text = wire.text_of(as_object(status.get("message")) or payload)
    reply_context = as_str(payload.get("contextId")) or context
    if not wire.file_safe(reply_context):
        raise ValueError("invalid peer contextId")
    return Reply(text, reply_context, as_str(status.get("state")) or "")


@dataclass(slots=True)
class Metrics:
    """Client counters belong to one conversation. Parallel calls share them."""

    sent: int = 0
    received: int = 0
    failed: int = 0
    elapsed: float = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def summary(self) -> str:
        with self.lock:
            average = round(self.elapsed * 1000 / max(1, self.received + self.failed))
            return (f"Metrics: {self.received} in / {self.sent} out, {self.received} completed, "
                    f"{self.failed} failed, avg {average}ms")


def metrics(ctx: ToolContext) -> Metrics:
    return ctx.state.extra.setdefault("a2a.metrics", Metrics())


def _send(ctx: ToolContext, peer: Peer, message: str, context: str, counts: Metrics) -> Reply:
    card = fetch(ctx, peer, optional=True)
    url, tenant = endpoint(peer, card)
    context = context or wire.context_id()
    request = wire.task_id()
    safe = wire.scrub(peer.mask(message), secrets=held_secrets(ctx.environ))
    params: JsonObject = {"message": wire.message(safe, context, role=wire.ROLE_USER)}
    if tenant:
        params["tenant"] = tenant
    logs = Logs(ctx.home.path)
    logs.audit("outbound", peer.name, request, safe)
    logs.append(context, "user", safe, request)
    with counts.lock:
        counts.sent += 1
    response = _request(ctx, peer, url, body={"jsonrpc": "2.0", "method": "SendMessage",
                                             "params": params, "id": request})
    reply = unpack(response, context)
    text = peer.mask(reply.text)
    if reply.failed:
        return Reply(f"Peer '{peer.name}' returned an error: {text}", failed=True)
    logs.append(reply.context, "agent", text, request)
    return replace(reply, text=text)


def send(ctx: ToolContext, peer: Peer, message: str, context: str) -> Reply:
    counts = metrics(ctx)
    start = time.monotonic()
    try:
        reply = _send(ctx, peer, message, context, counts)
    except signatures.Rejected as error:
        reply = Reply(f"Peer '{peer.name}' Agent Card rejected: {error}", failed=True)
    except HttpError as error:
        if error.status in (401, 403):
            reason = f"peer '{peer.name}' rejected auth (HTTP {error.status}). Check the configured token."
        elif error.status == 429:
            reason = f"peer '{peer.name}' rate limited us (HTTP 429). Retry later."
        else:
            reason = f"call to '{peer.name}' failed — HTTP {error.status}."
        reply = Reply(f"Error: {reason}", failed=True)
    except UNREACHABLE as error:
        ctx.cancel.check()
        reason = error.refusal.value if isinstance(error, Blocked) else type(error).__name__
        reply = Reply(f"Error: call to '{peer.name}' failed — {reason}.", failed=True)
    with counts.lock:
        counts.elapsed += time.monotonic() - start
        counts.failed += int(reply.failed)
        counts.received += int(not reply.failed)
    return reply
