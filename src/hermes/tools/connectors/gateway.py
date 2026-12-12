"""Authenticated connector transport. Only operator-selected origins receive the bearer.
The model supplies account names and requests, never a destination URL.
"""

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit

from hermes.core.config.views import NousSection, ToolsConnectorsSection
from hermes.core.json import JsonObject, NotJson, as_object, parse_object
from hermes.model.credentials.connectors import Access, Identity, Unavailable
from hermes.tools.net import Http, HttpError, TooLarge

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

_DISABLED = "Connectors are not available in this session."
_INVALID = "The connector gateway returned an invalid response."
_CODE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


class Failure(Exception):
    def __init__(self, message: str, *, code: str = "UNAVAILABLE", status: int = 0,
                 retry_after: float = 0) -> None:
        super().__init__(message)
        self.code, self.status, self.retry_after = code, status, retry_after


def _identity(ctx: ToolContext) -> Identity:
    return Identity(ctx.home.path, ctx.environ, ctx.platform)


def enabled(ctx: ToolContext) -> bool:
    if ctx.config.get("tools.connectors") is False:
        return False
    return ctx.config.view(ToolsConnectorsSection).enabled


def available(ctx: ToolContext) -> bool:
    return enabled(ctx) and _identity(ctx).available()


def pending(ctx: ToolContext) -> bool:
    return enabled(ctx) and ctx.config.view(NousSection).guest and _identity(ctx).pending()


def _origin(ctx: ToolContext) -> str:
    env = ctx.environ
    scheme = env.get("TOOL_GATEWAY_SCHEME", "").strip().lower() or "https"
    domain = env.get("TOOL_GATEWAY_DOMAIN", "").strip().strip("/") or "nousresearch.com"
    explicit = env.get("CONNECTOR_GATEWAY_URL", "").strip().rstrip("/")
    origin = explicit or f"{scheme}://connector-gateway.{domain}"
    try:
        target = urlsplit(origin)
        local = target.hostname in {"localhost", "127.0.0.1", "::1"}
        if ((target.scheme == "https" or (target.scheme == "http" and local)) and target.hostname
                and target.username is None and not target.path and not target.query and not target.fragment
                and target.port != 0):
            return origin
    except ValueError:
        pass
    raise Failure("The connector gateway origin is invalid.")


def rows(document: JsonObject, key: str) -> list[JsonObject]:
    value = document.get(key)
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise Failure(_INVALID)
    return [row for row in value if isinstance(row, dict)]


def link(raw: object) -> str | None:
    if not isinstance(raw, str) or any(c.isspace() or ord(c) < 32 for c in raw) or "\\" in raw:
        return None
    try:
        parsed = urlsplit(raw)
        if parsed.scheme == "https" and parsed.hostname and parsed.username is None:
            return raw
    except ValueError:
        pass
    return None


@dataclass(frozen=True, slots=True)
class Client:
    origin: str
    access: Access
    http: Http
    return_to: str = ""

    @classmethod
    def open(cls, ctx: ToolContext, *, claim: bool = False) -> Client:
        if not enabled(ctx):
            raise Failure(_DISABLED)
        origin = _origin(ctx)
        try:
            access = _identity(ctx).access(claim=claim and pending(ctx))
        except (Unavailable, ValueError, OSError) as exc:
            raise Failure(str(exc) if isinstance(exc, Unavailable) else _DISABLED, code="NO_TOKEN") from exc
        target = ""
        if ctx.platform == "desktop":
            target = "hermes-desktop-dev" if ctx.environ.get("HERMES_DESKTOP_DEV_SERVER") else "hermes-desktop"
        return cls(origin, access, Http(ctx.environ, cancel=ctx.cancel), target)

    def request(self, method: str, resource: str, body: JsonObject | None = None, *,
                portal: bool = False, key: str = "", timeout: float | None = None) -> JsonObject:
        origin = self.access.portal if portal else self.origin
        if portal and (self.access.gateway_only or not origin):
            raise Failure("Sign in to Nous Portal to manage individual accounts.", code="NO_TOKEN")
        url = origin + ("/api" if portal else "") + "/v1/connectors" + resource
        token = self.access.token.reveal()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if key:
            headers["x-idempotency-key"] = key
        try:
            response = self.http.request(method, url, headers=headers, json_body=body, redirects=0,
                                         max_bytes=16 * 1024 * 1024, raise_for_status=False, timeout=timeout)
        except (HttpError, TooLarge, OSError, ValueError) as exc:
            raise Failure("The connector gateway could not be reached.") from exc
        status = response.status
        try:
            payload = parse_object(response.body)
        except NotJson as exc:
            if 200 <= status < 300:
                raise Failure(_INVALID) from exc
            payload = {}
        if token in json.dumps(payload, ensure_ascii=False):
            raise Failure("The connector response included its access credential and was withheld.")
        if 200 <= status < 300:
            return payload
        error = as_object(payload.get("error")) or payload
        code = error.get("code")
        reason = code if isinstance(code, str) and _CODE.fullmatch(code) else "GATEWAY_ERROR"
        message = {
            401: "Sign in to Nous Portal again to use this connector.",
            403: "This account cannot access the requested connector.",
            404: "The requested connector or account was not found.",
            409: "The account name is already in use. Choose another name.",
            429: "The connector gateway is busy. Try again later.",
        }.get(status, f"Connector request failed (HTTP {status}, {reason}).")
        delay = response.headers.get("retry-after", "").strip()
        retry = float(delay) if delay.isascii() and delay.isdigit() else 0
        raise Failure(message, code=reason, status=status, retry_after=retry)

    def catalog(self) -> list[JsonObject]:
        found: list[JsonObject] = []
        seen: set[str] = set()
        cursor = ""
        for _ in range(100):
            suffix = "&cursor=" + quote(cursor, safe="") if cursor else ""
            page = self.request("GET", "?limit=50" + suffix)
            found.extend(rows(page, "items"))
            token = page.get("nextCursor")
            if not token:
                return found
            if not isinstance(token, str) or token in seen:
                break
            seen.add(token)
            cursor = token
        raise Failure("The connector directory did not finish loading.")

    def accounts(self) -> list[JsonObject]:
        return rows(self.request("GET", "/accounts", portal=True), "accounts")
