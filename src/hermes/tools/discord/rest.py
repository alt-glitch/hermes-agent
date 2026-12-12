"""Discord's REST API (v10) with a bot token: one request, its decoded JSON, Discord's refusal as `ApiError`.

The token goes to discord.com only: a redirect is never followed (it would carry the `Authorization`
header to wherever it points), it is answered as the refusal it is. Bodies are capped (4 MiB, an error
body 64 KiB) so a misbehaving answer cannot grow without bound.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from hermes.core.json import JsonObject, JsonValue, as_object
from hermes.core.units import Seconds, seconds
from hermes.tools.net import DIRECT, Endpoints, Http, TooLarge

API: Final = "https://discord.com/api/v10"
ORIGIN: Final = "https://discord.com"
USER_AGENT: Final = "Hermes-Agent (https://github.com/NousResearch/hermes-agent)"
BODY_LIMIT: Final = 4 * 1024 * 1024
ERROR_BODY_LIMIT: Final = 64 * 1024
CALL_TIMEOUT: Final = seconds(15.0)


class ApiError(Exception):
    """Discord answered with a status outside 2xx; *body* is its (capped) answer text."""

    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"Discord API error {status}: {body}")
        self.status, self.body = status, body


class Malformed(Exception):
    """Discord's answer lacks a field every answer of its kind carries. Reads as the field's name, quoted."""

    def __init__(self, field: str) -> None:
        super().__init__(repr(field))


@dataclass(frozen=True, slots=True)
class Rest:
    http: Http
    token: str = field(repr=False)
    endpoints: Endpoints = DIRECT

    def call(self, method: str, route: str, *, params: Mapping[str, str] | None = None,
             body: JsonObject | None = None, timeout: Seconds = CALL_TIMEOUT) -> JsonValue:
        """The decoded answer; None for 204. Raises `ApiError`, `ValueError` (an answer that is not JSON),
        `OSError` (the network)."""
        headers = {"Authorization": f"Bot {self.token}", "Content-Type": "application/json"}
        try:
            response = self.http.request(
                method, self.endpoints.url(API + route), headers=headers, params=params,
                body=None if body is None else json.dumps(body).encode("utf-8"), max_bytes=BODY_LIMIT,
                redirects=0, timeout=timeout, raise_for_status=False)
        except TooLarge:
            raise ApiError(502, f"Discord API response body exceeded {BODY_LIMIT} bytes.") from None
        if not 200 <= response.status < 300:
            oversized = len(response.body) > ERROR_BODY_LIMIT
            text = (f"Discord API error body exceeded {ERROR_BODY_LIMIT} bytes." if oversized
                    else response.body.decode("utf-8", "replace"))
            raise ApiError(response.status, text.replace(self.token, "***"))
        if response.status == 204:
            return None
        return json.loads(response.body.decode("utf-8"))


def need(obj: JsonObject, field: str) -> JsonValue:
    if field not in obj:
        raise Malformed(field)
    return obj[field]


def obj(value: JsonValue) -> JsonObject:
    """An answer (or a part of one) that must be an object; a missing optional part reads as empty."""
    return as_object(value) or {}


def objects(value: JsonValue) -> list[JsonObject]:
    """The objects of a list answer (anything else in it is skipped)."""
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []
