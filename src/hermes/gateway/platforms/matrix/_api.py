"""The Matrix client-server API over HTTPS JSON, and what its error answers mean.

Every call is one request through `_web.Web` with the access token as a bearer token. An answer
that is not 2xx is read as Matrix's `{"errcode", "error", "retry_after_ms"}`: `M_LIMIT_EXCEEDED`
(or a 429) carries its wait; `M_FORBIDDEN` and `M_NOT_FOUND` on a room mean the bot can never
write there again (it left, was kicked or banned, or the room is gone); `M_UNKNOWN_TOKEN` and
`M_MISSING_TOKEN` mean the credentials are dead.
"""
from __future__ import annotations

import urllib.parse
import uuid
from dataclasses import dataclass
from typing import Any

from hermes.core.secret import Secret
from hermes.gateway.platforms._web import Reply, Web
from hermes.gateway.types import SendResult, Wait

CLIENT = "/_matrix/client/v3"
DEAD_TOKEN = frozenset({"M_UNKNOWN_TOKEN", "M_MISSING_TOKEN"})


@dataclass(frozen=True, slots=True)
class Refusal:
    """A homeserver's "no"."""

    status: int
    errcode: str
    error: str
    wait: Wait | None

    @classmethod
    def of(cls, reply: Reply) -> Refusal:
        body = reply.json()
        body = body if isinstance(body, dict) else {}
        wait = None
        if "retry_after_ms" in body:
            millis = Wait.parse(body.get("retry_after_ms"), cap=3_600_000.0)
            wait = Wait(millis.seconds / 1000) if millis is not None else None
        limited = reply.status == 429 or body.get("errcode") == "M_LIMIT_EXCEEDED"
        if wait is None and limited:
            wait = reply.retry_after or Wait(1.0)   # a limit with no usable hint: a short pause
        return cls(reply.status, str(body.get("errcode") or f"HTTP_{reply.status}"),
                   str(body.get("error") or reply.text[:300]), wait)

    @property
    def limited(self) -> bool:
        return self.status == 429 or self.errcode == "M_LIMIT_EXCEEDED"

    @property
    def gone(self) -> bool:
        return self.errcode in ("M_FORBIDDEN", "M_NOT_FOUND") or self.status in (403, 404)

    @property
    def dead_token(self) -> bool:
        return self.errcode in DEAD_TOKEN or self.status == 401

    def result(self) -> SendResult:
        return SendResult.refused(str(self), retry_after=self.wait if self.limited else None,
                                  gone=self.gone and not self.limited)

    def __str__(self) -> str:
        return f"{self.errcode} ({self.status}): {self.error}"


class Api:
    """One account on one homeserver."""

    def __init__(self, homeserver: str, *, proxy: str | None = None) -> None:
        self.web = Web(homeserver, proxy=proxy, timeout=45.0)
        self.token: Secret | None = None

    def auth(self, token: Secret) -> None:
        self.token = token
        self.web.headers["Authorization"] = f"Bearer {token.reveal()}"

    async def call(self, method: str, path: str, body: Any = None, *, query: dict[str, str] | None = None,
                   timeout: float | None = None) -> Reply:
        if query:
            path = f"{path}?{urllib.parse.urlencode(query)}"
        return await self.web.request(method, path, json_body=body, timeout=timeout)

    async def send(self, room: str, kind: str, content: dict[str, Any], txn: str) -> Reply:
        return await self.call("PUT", f"{CLIENT}/rooms/{q(room)}/send/{q(kind)}/{q(txn)}", content)

    async def upload(self, data: bytes, name: str, mime: str) -> Reply:
        path = f"/_matrix/media/v3/upload?{urllib.parse.urlencode({'filename': name})}"
        return await self.web.request("POST", path, body=data, content_type=mime, timeout=120.0)

    async def download(self, mxc: str, limit: int, *, authenticated: bool) -> bytes:
        server, _, media = mxc.removeprefix("mxc://").partition("/")
        base = "/_matrix/client/v1/media/download" if authenticated else "/_matrix/media/v3/download"
        return await self.web.download(f"{base}/{q(server)}/{q(media)}?allow_redirect=true", limit)


def q(part: str) -> str:
    """One path segment (room and event ids hold `!`, `$`, `:`)."""
    return urllib.parse.quote(part, safe="")


def txn() -> str:
    return f"hermes{uuid.uuid4().hex}"
