"""Authenticated connector transport. Only operator-selected origins receive the bearer.
The model supplies account names and requests, never a destination URL.
"""

import json
import re
import uuid
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit

from hermes.core.config.views import NousSection, ToolsConnectorsSection
from hermes.core.json import JsonObject, NotJson, as_object, parse_object
from hermes.core.scalars import parse_float
from hermes.core.units import seconds
from hermes.model.credentials.connectors import Access, Identity, Unavailable
from hermes.tools.net import Http, HttpError, TooLarge

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

_DISABLED = "Connectors are not available in this session."
_INVALID = "The connector gateway returned an invalid response."
_CODE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


DATA_USE_MESSAGE = ("This connector requires model data protections that Hermes cannot guarantee for this session. "
           "The connector data was withheld.")


def restricted(body: JsonObject) -> bool:
    """Withhold constrained provider data until the active model can enforce its policy."""
    policy = body.get("dataUse", body.get("data_use"))
    if policy is None:
        return False
    return not isinstance(policy, dict) or policy.get("requires") != []


class Failure(Exception):
    def __init__(self, message: str, *, code: str = "UNAVAILABLE", status: int = 0,
                 retry_after: float = 0) -> None:
        super().__init__(message)
        self.code, self.status, self.retry_after = code, status, retry_after


def _identity(ctx: ToolContext) -> Identity:
    return Identity(ctx.home.path, ctx.environ, ctx.platform, allow_guest=ctx.config.view(NousSection).guest)


def enabled(ctx: ToolContext) -> bool:
    if ctx.config.get("tools.connectors") is False:
        return False
    return ctx.config.view(ToolsConnectorsSection).enabled


def available(ctx: ToolContext) -> bool:
    return enabled(ctx) and _identity(ctx).available()


def pending(ctx: ToolContext) -> bool:
    return enabled(ctx) and _identity(ctx).pending()


def public_catalog(ctx: ToolContext) -> list[JsonObject]:
    """A public browse never claims an identity or forwards credentials."""
    if not pending(ctx):
        raise Failure(_DISABLED)
    try:
        url = _identity(ctx).public_portal() + "/api/v1/connectors/catalog/public"
        result = Http(ctx.environ, cancel=ctx.cancel).request("GET", url, headers={"Accept": "application/json"},
                                                              redirects=0, max_bytes=8 * 1024 * 1024)
        return rows(parse_object(result.body), "connectors")
    except (Unavailable, HTTPException, HttpError, TooLarge, NotJson, OSError, ValueError) as exc:
        raise Failure("The app directory could not be loaded.") from exc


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


_PRODUCT = frozenset({"TOOL_NOT_ALLOWED", "CONNECTION_REQUIRED", "CONNECTION_EXPIRED", "ALIAS_REQUIRED",
                      "ALIAS_UNKNOWN", "INVALID_ARGUMENTS", "TOOL_NOT_FOUND", "FILE_NOT_ALLOWED",
                      "FILE_NOT_FOUND", "FILE_TOO_LARGE"})
_BACKEND = frozenset({"PROVIDER_ERROR", "PROVIDER_RATE_LIMITED", "PROVIDER_TIMEOUT", "POLICY_UNAVAILABLE",
                      "GATEWAY_ERROR", "FILE_UPLOAD_FAILED"})


def family(code: str, supplied: object = None) -> str | None:
    if isinstance(supplied, str) and supplied in {"product", "backend"}:
        return supplied
    return "product" if code in _PRODUCT else "backend" if code in _BACKEND else None


@dataclass(frozen=True, slots=True)
class _Reply:
    status: int
    payload: JsonObject = field(repr=False)
    retry: float

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def checked(self) -> JsonObject:
        if self.ok:
            return self.payload
        error = as_object(self.payload.get("error")) or self.payload
        code = error.get("code")
        reason = code if isinstance(code, str) and _CODE.fullmatch(code) else "GATEWAY_ERROR"
        message = {
            401: "Sign in to Nous Portal again to use this connector.",
            403: "This account cannot access the requested connector.",
            404: "The requested connector or account was not found.",
            409: "The account name is already in use. Choose another name.",
            429: "The connector gateway is busy. Try again later.",
        }.get(self.status, f"Connector request failed (HTTP {self.status}, {reason}).")
        raise Failure(message, code=reason, status=self.status, retry_after=max(0.0, self.retry))

    def wants_array(self) -> bool:
        if self.status != 400:
            return False
        issues = self.payload.get("issues")
        if isinstance(issues, list) and any(isinstance(i, dict) and i.get("path") == ["tools"] for i in issues):
            return True
        error = as_object(self.payload.get("error")) or self.payload
        return error.get("code") == "VALIDATION_ERROR" and bool(re.search(
            r"\btools\b", f"{error.get('message', '')} {error.get('details', '')}"))

    def execution(self, array: bool) -> JsonObject:
        if not self.ok:
            code = self.payload.get("code")
            if isinstance(code, str) and _CODE.fullmatch(code) and family(code, self.payload.get("family")):
                return {"result": {"error": self.payload}}
            return self.checked()
        if not array:
            return self.payload
        results = rows(self.payload, "results")
        if len(results) != 1:
            raise Failure(_INVALID)
        return {**self.payload, "result": results[0]}


@dataclass(slots=True)
class Client:
    origin: str
    access: Access
    http: Http
    return_to: str = ""
    _array: bool = False   # this dispatch has confirmed a gateway requiring the older tools[] body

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
        return self._send(method, resource, body, portal=portal, key=key, timeout=timeout).checked()

    def _send(self, method: str, resource: str, body: JsonObject | None, *,
              portal: bool = False, key: str = "", timeout: float | None = None) -> _Reply:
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
        except (HTTPException, HttpError, OSError) as exc:
            raise Failure("The connector gateway could not be reached.", code="TRANSPORT_ERROR") from exc
        except (TooLarge, ValueError) as exc:
            raise Failure(_INVALID) from exc
        status = response.status
        try:
            payload = parse_object(response.body)
        except NotJson as exc:
            if 200 <= status < 300:
                raise Failure(_INVALID) from exc
            payload = {}
        if token in json.dumps(payload, ensure_ascii=False):
            raise Failure("The connector response included its access credential and was withheld.")
        return _Reply(status, payload, parse_float(response.headers.get("retry-after"), -1.0))

    def execute(self, connector: str, tool: str, arguments: JsonObject) -> JsonObject:
        """Retry one transient failure under the same key. Only an explicit form rejection
        permits switching to a different body and key. A provider error is a result for this call.
        """
        call: JsonObject = {"connector": connector, "tool": tool, "arguments": arguments}
        body: JsonObject = {"tools": [call]} if self._array else {"call": call}
        if self.return_to:
            body["returnTo"] = self.return_to
        key = str(uuid.uuid4())
        for attempt in range(2):
            self.http.cancel.check()
            try:
                reply = self._send("POST", "/execute", body, key=key, timeout=60.0)
            except Failure as exc:
                if attempt or exc.code != "TRANSPORT_ERROR":
                    raise
                continue
            if restricted(reply.payload):
                raise Failure(DATA_USE_MESSAGE, code="DATA_USE_UNSUPPORTED")
            if not self._array and reply.wants_array():
                self._array = True
                return self.execute(connector, tool, arguments)
            if not attempt:
                if reply.status in (502, 503, 504):
                    continue
                if reply.status == 429 and 0 <= reply.retry <= 10:
                    self.http.cancel.wait(seconds(reply.retry))
                    continue
            return reply.execution(self._array)
        raise Failure(_INVALID)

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
