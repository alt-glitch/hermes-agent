"""Generic webhooks: signed HTTP POSTs from other services (GitHub, GitLab, Svix, Linear, your own) start
agent runs, and the answer goes where the route says.

Configured by `WEBHOOK_ENABLED=true` (or a `webhook:` block), `WEBHOOK_PORT` / `port` (8644), `host`
(every interface), `WEBHOOK_SECRET` / `secret` (the routes' default secret), `rate_limit` (30 a minute
per route), `max_body_bytes` (1 MiB), `script_timeout_seconds` (30), `gh_command` (`gh`) and `routes`
(`_routes`), plus the dynamic routes in `<home>/webhook_subscriptions.json`.

In: `POST /webhooks/<route>`: the body cap, then the signature (`_sign`; a bad one is the same 404
as an unknown route, so route names cannot be probed), the rate limit, the body (JSON, else a form),
the route's `events` (`X-GitHub-Event`, `X-GitLab-Event`, the body's `event_type` or `type`), its
filters and script (`_payload`), then the prompt. Each delivery is its own conversation: the chat id
is `webhook:v2:<base64 of [profile, route, delivery id]>` and the message id the provider's delivery
id (`X-GitHub-Delivery`, `svix-id`, `webhook-id`, `X-Request-ID`, else a fresh one), so a provider's
retry is answered from the ledger, not run again. The run is admitted before the 202 answer.
`GET /health` answers `{"status": "ok", "platform": "webhook"}`.

Out: the route's `deliver`: `log` writes the answer to the gateway log, `github_comment` posts it
with `gh pr comment` (`deliver_extra.repo`, `.pr_number`, rendered from the payload). `deliver_only`
routes post the rendered prompt without a run (200 delivered, 502 refused). `cron_job` routes queue
a run of that job for the profile's scheduler (202). Delivery to another chat platform, route
`skills`/`toolsets`, `coalesce` and `mirror_to_session` need the gateway (see the platform's
report); such routes are refused or run plainly, and say so in the log.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
import urllib.parse
import uuid
from collections import OrderedDict, deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_bool, parse_int
from hermes.core.secret import Secret
from hermes.gateway._http import Request, Response, serve_on
from hermes.gateway.adapter import Command, Fatal, JobTrigger, Listener, Sink
from hermes.gateway.platforms.webhook import _sign
from hermes.gateway.platforms.webhook._payload import Filters, child_env, render, render_extra, run_script
from hermes.gateway.platforms.webhook._routes import SUBSCRIPTIONS, Route, RouteError, Table, parse, usable
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    Inbound,
    MediaRef,
    Outbound,
    Outcome,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.webhook")

CAPS = AdapterCaps(max_len=65536)   # one GitHub comment holds 65,536 characters
_REPO = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_DELIVERY_HEADERS = ("x-github-delivery", "svix-id", "webhook-id", "x-request-id")
_LOCAL_TARGETS = frozenset({"log", "github_comment"})


@dataclass(frozen=True, slots=True)
class Destination:
    """Where the answer to one delivery goes, its templates already rendered from the payload."""

    route: str
    deliver: str
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Options:
    host: str = ""
    port: int = 8644
    rate_limit: int = 30
    max_body: int = 1 << 20
    script_timeout: float = 30.0
    gh: str = "gh"


def chat_id(profile: str | None, route: str, delivery: str) -> str:
    """`main`'s chat id for one delivery: a canonical JSON triple, base64url without padding."""
    raw = json.dumps((profile or "default", route, delivery), ensure_ascii=False, separators=(",", ":"))
    return "webhook:v2:" + base64.urlsafe_b64encode(raw.encode()).decode("ascii").rstrip("=")


def _answer(status: int, value: Mapping[str, Any]) -> Response:
    return Response.json(status, value)


def _error(message: str, status: int) -> Response:
    return Response.json(status, {"error": message})


class WebhookAdapter:
    listener: Listener | None = None   # set by `create` from the settings (run 3)
    jobs: JobTrigger | None = None     # the profile's scheduler, for `cron_job` routes (run 4)
    caps = CAPS

    def __init__(self, table: Table, options: Options, filters: Filters, home: Home, env: Mapping[str, str],
                 gh_env: Mapping[str, str]) -> None:
        self.table = table
        self.options = options
        self.filters = filters
        self.home = home
        self.env = env
        self.gh_env = gh_env
        self._closed = asyncio.Event()
        self._hits: dict[str, deque[float]] = {}
        self._warned: set[str] = set()   # routes told about legacy V1 signatures
        self._told: set[str] = set()     # routes told about what they use that is not served
        self._destinations: OrderedDict[str, Destination] = OrderedDict()

    async def connect(self) -> Identity:
        self._closed.clear()
        return Identity("webhook", "webhook")

    async def listen(self, sink: Sink) -> None:
        async def handle(request: Request) -> Response:
            return await self._handle(request, sink)

        try:
            server = await serve_on(self.listener, handle, self.options.host, self.options.port)
        except OSError as error:
            raise OSError(f"[webhook] Could not bind {self.options.host or 'all interfaces'}:{self.options.port}: "
                          f"{error}. Set a different host or port in config.yaml under platforms.webhook.extra.") \
                from None
        self.table.reload()   # the routes `hermes webhook subscribe` wrote count from the start, as on `main`
        log.info("[webhook] Listening on %s:%d — routes: %s", self.options.host or "* (all interfaces, IPv4+IPv6)",
                 self.options.port, ", ".join(self.table.names()) or "(none configured)")
        try:
            await self._closed.wait()
        finally:
            server.close()

    async def _handle(self, request: Request, sink: Sink) -> Response:
        if request.path == "/health" and request.method == "GET":
            return _answer(200, {"status": "ok", "platform": "webhook"})
        name = request.path.removeprefix("/webhooks/") if request.path.startswith("/webhooks/") else None
        if request.method != "POST" or not name or "/" in name:
            return _error("Not found", 404)
        route = self.table.get(name)
        if route is None or not route.serves(None):
            return _error(f"Unknown route: {name}", 404)
        if not route.enabled:
            return _error(f"Route disabled: {name}", 403)
        if len(request.body) > self.options.max_body:
            return _error("Payload too large", 413)
        if not route.unsigned and not _sign.valid(request.headers, request.body, route.secret.reveal(), route.signature,
                                                        name, self._warned):
            log.warning("[webhook] Invalid signature for route %s", name)
            return _error(f"Unknown route: {name}", 404)
        if not self._within_rate(name):
            return _error("Rate limit exceeded", 429)
        payload = _parse(request.body)
        if payload is None:
            return _error("Cannot parse body", 400)
        return await self._event(request, route, payload, sink)

    def _within_rate(self, route: str) -> bool:
        window = self._hits.setdefault(route, deque())
        now = time.monotonic()
        while window and window[0] < now - 60.0:
            window.popleft()
        if len(window) >= self.options.rate_limit:
            return False
        window.append(now)
        return True

    async def _event(self, request: Request, route: Route, payload: dict[str, Any], sink: Sink) -> Response:
        headers = request.headers
        delivery = next((headers[h] for h in _DELIVERY_HEADERS if headers.get(h)), None) or uuid.uuid4().hex
        event = (headers.get("x-github-event") or headers.get("x-gitlab-event") or payload.get("event_type")
                 or payload.get("type") or "unknown")
        event = str(event)
        if route.events and event not in route.events:
            log.debug("[webhook] Ignoring event %s for route %s (allowed: %s)", event, route.name, route.events)
            return _answer(200, {"status": "ignored", "event": event})
        if not self.filters.match(route.filters, payload, event, headers):
            log.info("[webhook] filtered event=%s route=%s", event, route.name)
            return _answer(200, {"status": "ignored", "reason": "filter", "route": route.name})
        if route.script:
            changed = await asyncio.to_thread(run_script, route.script, payload, self.home.path,
                                              self.options.script_timeout, self.env, _redactor())
            if changed is None:
                log.info("[webhook] script ignored event=%s route=%s", event, route.name)
                return _answer(200, {"status": "ignored", "reason": "script", "route": route.name})
            payload = changed
        prompt = render(route.prompt, payload, event, route.name)
        target = Destination(route.name, route.deliver, render_extra(route.deliver_extra, payload))
        if route.cron_job:
            return self._fire(route, prompt, event, delivery)
        if route.deliver_only:
            return await self._direct(prompt, target, event, delivery)
        self._unsupported(route)
        chat = chat_id(None, route.name, delivery)
        self._remember(chat, target)
        log.info("[webhook] POST event=%s route=%s prompt_len=%d delivery=%s", event, route.name, len(prompt), delivery)
        inbound = Inbound(chat=ChatRef("webhook", ids.chat_id(chat), ChatType.WEBHOOK, name=f"webhook/{route.name}"),
                          sender=Sender(ids.user_id(f"webhook:{route.name}"), route.name),
                          message_id=ids.platform_message_id(delivery), text=prompt, at=0.0)
        try:
            await sink(inbound)
        except Exception:
            log.exception("[webhook] Durable admission failed for %s", delivery)
            return _error("Admission unavailable; retry this delivery", 503)
        return _answer(202, {"status": "accepted", "route": route.name, "event": event, "delivery_id": delivery})

    def _fire(self, route: Route, prompt: str, event: str, delivery: str) -> Response:
        """`cron_job`: run that existing job now, the rendered prompt as this run's context; the job's
        own prompt, model and delivery apply. 202 at once; the run is the scheduler's (`main`'s
        `_handle_cron_trigger`)."""
        job = str(route.cron_job)
        if self.jobs is None:
            log.error("[webhook] cron-trigger route=%s job=%s: no scheduler serves this profile", route.name, job)
            return _error("cron_job routes need the profile's scheduler", 501)
        log.info("[webhook] cron-trigger event=%s route=%s job=%s delivery=%s", event, route.name, job, delivery)
        context = (f"This run was triggered by webhook event '{event}' on route '{route.name}' "
                   f"(not the schedule).\n\n{prompt}")
        refused = self.jobs.fire(job, context)
        if refused is not None:
            log.warning("[webhook] cron-trigger job=%s route=%s did not complete cleanly: %s", job, route.name, refused)
        return _answer(202, {"status": "accepted", "route": route.name, "cron_job": job, "event": event,
                             "delivery_id": delivery})

    def _unsupported(self, route: Route) -> None:
        missing = [what for what, used in (("skills", route.skills), ("coalesce", route.coalesce),
                                           ("mirror_to_session", route.mirror),
                                           (f"deliver: {route.deliver}", route.deliver not in _LOCAL_TARGETS)) if used]
        if missing and route.name not in self._told:
            self._told.add(route.name)
            log.warning("[webhook] Route '%s' uses %s, which this gateway does not serve yet; the event runs "
                        "without it", route.name, ", ".join(missing))

    def _remember(self, chat: str, target: Destination) -> None:
        self._destinations[chat] = target
        self._destinations.move_to_end(chat)
        while len(self._destinations) > 4096:
            self._destinations.popitem(last=False)

    async def _direct(self, prompt: str, target: Destination, event: str, delivery: str) -> Response:
        log.info("[webhook] direct-deliver event=%s route=%s target=%s msg_len=%d delivery=%s", event, target.route,
                 target.deliver, len(prompt), delivery)
        result = await self._deliver(target, prompt)
        if result.outcome is Outcome.OK:
            return _answer(200, {"status": "delivered", "route": target.route, "target": target.deliver,
                                 "delivery_id": delivery})
        log.warning("[webhook] direct-deliver target rejected route=%s target=%s error=%s", target.route,
                    target.deliver, result.error)
        return _answer(502, {"status": "error", "error": "Delivery failed", "delivery_id": delivery})

    # --- out -----------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return SendResult.refused("webhook deliveries carry text only")
        target = self._destinations.get(out.target.chat.chat_id)
        if target is None:
            log.warning("[webhook] Destination unavailable for %s", out.target.chat.chat_id)
            return SendResult.refused("Webhook destination unavailable or unauthorized")
        return await self._deliver(target, out.text)

    async def _deliver(self, target: Destination, text: str) -> SendResult:
        if target.deliver == "log":
            log.info("[webhook] Response for %s (%d chars)", target.route, len(text))
            log.debug("[webhook] Response text for %s: %s", target.route, text)
            return SendResult.ok(None)
        if target.deliver == "github_comment":
            return await self._comment(target, text)
        log.error("[webhook] Route '%s' delivers to %s, which needs cross-platform delivery from the gateway",
                  target.route, target.deliver)
        return SendResult.refused(f"cross-platform delivery to {target.deliver} is not available")

    async def _comment(self, target: Destination, text: str) -> SendResult:
        repo, number = str(target.extra.get("repo") or ""), str(target.extra.get("pr_number") or "")
        if not repo or not number:
            log.error("[webhook] github_comment delivery missing repo or pr_number")
            return SendResult.refused("Missing repo or pr_number")
        if not (number.isascii() and number.isdigit()) or int(number) <= 0:
            log.error("[webhook] invalid pr_number: %r", number)
            return SendResult.refused("Invalid pr_number")
        if not _REPO.fullmatch(repo):
            log.error("[webhook] invalid repo format: %r", repo)
            return SendResult.refused("Invalid repo format")
        try:
            child = await asyncio.create_subprocess_exec(
                self.options.gh, "pr", "comment", str(int(number)), "--repo", repo, "--body", text,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=dict(self.gh_env))
        except FileNotFoundError:
            log.error("[webhook] 'gh' CLI not found — install GitHub CLI for github_comment delivery")
            return SendResult.refused("gh CLI not installed")
        try:
            _out, err = await asyncio.wait_for(child.communicate(), timeout=30)
        except TimeoutError:
            child.kill()
            return SendResult.unknown("gh pr comment timed out")
        if child.returncode == 0:
            log.info("[webhook] Posted comment on %s#%s", repo, number)
            return SendResult.ok(None)
        error = err.decode("utf-8", "replace")
        log.error("[webhook] gh pr comment failed: %s", error)
        return SendResult.refused(error.strip() or f"gh exited {child.returncode}")

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("webhooks have no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("webhook deliveries cannot be edited")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise LookupError("webhook events carry no files")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()


def _parse(body: bytes) -> dict[str, Any] | None:
    """The body as JSON, else as a form; None when it is neither (or not an object)."""
    try:
        parsed = json.loads(body)
    except ValueError:
        try:
            return dict(urllib.parse.parse_qsl(body.decode("utf-8")))
        except UnicodeDecodeError:
            return None
    return parsed if isinstance(parsed, dict) else None


def _redactor() -> Any:
    from hermes.core.redact import Redactor

    redactor = Redactor()
    return lambda text: str(redactor.redact(text))


def create(settings: PlatformSettings, home: Home) -> WebhookAdapter:
    extra = settings.extra
    if parse_bool(settings.env("WEBHOOK_ENABLED"), default=True) is False and not extra:
        raise Fatal("WEBHOOK_ENABLED is off")
    host = str(extra.get("host") or "")
    block_secret = extra.get("secret")
    secret = settings.secret("WEBHOOK_SECRET") or (Secret(block_secret) if usable(block_secret) else None)
    options = Options(host=host, port=parse_int(settings.env("WEBHOOK_PORT") or extra.get("port"), 8644, lo=0,
                                                 hi=65535),
                      rate_limit=parse_int(extra.get("rate_limit"), 30, lo=1),
                      max_body=parse_int(extra.get("max_body_bytes"), 1 << 20, lo=1),
                      script_timeout=float(max(1, parse_int(extra.get("script_timeout_seconds"), 30))),
                      gh=str(extra.get("gh_command") or "gh"))
    raw_routes = extra.get("routes") or {}
    if not isinstance(raw_routes, Mapping):
        raise Fatal("[webhook] platforms.webhook.extra.routes must be a mapping of route names to routes")
    static: dict[str, Route] = {}
    for name, raw in raw_routes.items():
        try:
            static[str(name)] = parse(str(name), raw if isinstance(raw, Mapping) else {}, secret, host)
        except RouteError as error:
            raise Fatal(str(error)) from None
    table = Table(static, home.path / SUBSCRIPTIONS, secret, host)
    env = child_env(settings.secrets, home.path)
    gh_env = env | {k: v for k, v in settings.secrets.items()
                    if k in ("GH_TOKEN", "GITHUB_TOKEN", "GH_HOST", "GH_CONFIG_DIR", "XDG_CONFIG_HOME")}
    adapter = WebhookAdapter(table, options, Filters(home.path), home, env, gh_env)
    adapter.listener = settings.listener
    adapter.jobs = settings.jobs
    return adapter
