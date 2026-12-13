"""A plugin's HTTP routes on the gateway's listener (API 1.5).

An `[[http]]` row is served at `/api/plugins/<plugin id><path>`, where `main`'s dashboard served a plugin's
REST routes, for the clients that called them there (the mobile apps):

    [[http]]
    method = "POST"
    path = "/devices/{device_id}/pending"
    handler = "routes:pending"

    def pending(request: HttpRequest) -> HttpResponse | dict | list | ...:
        ...

Hermes checks the caller's credential before the handler runs (the gateway's session token, sent as
`X-Hermes-Session-Token` or `Authorization: Bearer`, as `main`'s dashboard took it) and picks the profile
from `?profile=` (its plugin answers; the launch profile when none is named). A plain return value is
answered 200 as JSON; `HttpError(status, detail)` is answered `{"detail": detail}` with that status, the
error shape `main`'s routes gave. The handler runs in a worker thread under the plugin call deadline
(`plugins.hook_callback_timeout`), so it may block.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes_plugin.memory import JsonValue

if TYPE_CHECKING:
    from hermes_plugin._internal.context import Plugin


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """One request to a plugin route. *path* is the part after the plugin's prefix; *params* the values of
    its `{name}` segments; *headers* have lowercase names."""

    method: str
    path: str
    params: Mapping[str, str]
    query: Mapping[str, str]
    headers: Mapping[str, str]
    body: bytes
    plugin: Plugin

    def json(self) -> JsonValue:
        """The body as JSON. Raises `HttpError(400)` when it is not JSON."""
        try:
            return json.loads(self.body or b"null")
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, "The request body must be JSON.") from None


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """An answer other than 200 JSON: a status, a body (bytes, or *json* encoded) and headers."""

    status: int = 200
    body: bytes = b""
    headers: tuple[tuple[str, str], ...] = ()
    json: JsonValue = None

    def encoded(self) -> tuple[bytes, tuple[tuple[str, str], ...]]:
        if self.json is None:
            return self.body, self.headers
        return json.dumps(self.json).encode(), (("Content-Type", "application/json"), *self.headers)


class HttpError(Exception):
    """Answer `{"detail": detail}` with *status* (400 bad input, 403 refused, 409 conflict, 503 busy...)."""

    def __init__(self, status: int, detail: JsonValue) -> None:
        super().__init__(detail if isinstance(detail, str) else json.dumps(detail))
        self.status = status
        self.detail = detail


__all__ = ["HttpError", "HttpRequest", "HttpResponse"]
