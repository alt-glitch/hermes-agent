"""The Matrix client-server API through mautrix's `ClientAPI`, as `main` drove it, and what its errors mean.

One aiohttp session per account and event loop, opened at connect: the adapter's proxy at the session
level (`main`: mautrix never forwards a per-request proxy), a SOCKS proxy through aiohttp-socks, TLS from
`hermes.core.tls`. mautrix's retries are off (its default), so whether a write may go again is the adapter's call.

What a call's failure means: a homeserver's error answer raises `Refusal` (mautrix's `errcode` and status;
`M_LIMIT_EXCEEDED` or a 429 carries its wait), a request that never left raises `NotSent`, one whose answer
never came raises `Lost`. mautrix drops the body of an error answer once it has read `errcode` and `error`,
so `retry_after_ms` (and a 429's `Retry-After`) is kept by a session middleware for the call that got it.
`M_FORBIDDEN` and `M_NOT_FOUND` on a room mean the bot can never write there again (it left, was kicked or
banned, or the room is gone); `M_UNKNOWN_TOKEN` and `M_MISSING_TOKEN` mean the credentials are dead.
"""

import asyncio
import contextlib
import contextvars
import json
import os
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Any

import aiohttp
import aiohttp_socks
from mautrix.api import HTTPAPI
from mautrix.client import ClientAPI
from mautrix.errors import MatrixConnectionError, MatrixRequestError, MatrixResponseError
from mautrix.types import EventID, EventType, Obj, RoomID, SerializerError, SpecVersions, SyncToken, UserID

from hermes.core import tls
from hermes.core.secret import Secret
from hermes.gateway.platforms.http_client import Lost, NotSent
from hermes.gateway.types import SendResult, Wait

DEAD_TOKEN = frozenset({"M_UNKNOWN_TOKEN", "M_MISSING_TOKEN"})
_CHUNK = 65536


@dataclass(frozen=True, slots=True)
class _Hint:
    """An error answer's status and the waits it named: `retry_after_ms` in its body, `Retry-After` in its headers."""

    status: int
    body: Wait | None
    header: Wait | None


_HINT: contextvars.ContextVar[_Hint | None] = contextvars.ContextVar("matrix_hint", default=None)


async def _keep_hint(request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType) -> aiohttp.ClientResponse:
    """Session middleware: an error answer's waits, kept for the call awaiting it (same task, same context)."""
    response = await handler(request)
    if response.status >= 400:
        body = None
        with contextlib.suppress(aiohttp.ClientError, ValueError):
            data = json.loads(await response.read())   # read() keeps the body for mautrix's own reading
            if isinstance(data, dict) and "retry_after_ms" in data:
                millis = Wait.parse(data["retry_after_ms"], cap=3_600_000.0)
                body = Wait(millis.seconds / 1000) if millis is not None else None
        _HINT.set(_Hint(response.status, body, Wait.parse(response.headers.get("Retry-After"))))
    return response


@dataclass(frozen=True, slots=True)
class Refusal(Exception):
    """A homeserver's "no"."""

    status: int
    errcode: str
    error: str
    wait: Wait | None

    @classmethod
    def of(cls, error: MatrixRequestError, hint: _Hint | None) -> Refusal:
        return cls.answer(error.http_status, error.errcode, error.message or str(getattr(error, "text", "") or ""),
                          hint)

    @classmethod
    def answer(cls, status: int, errcode: str | None, text: str, hint: _Hint | None) -> Refusal:
        errcode = errcode or f"HTTP_{status}"
        text = text[:300]
        wait = hint.body if hint is not None else None
        if wait is None and (status == 429 or errcode == "M_LIMIT_EXCEEDED"):
            wait = (hint.header if hint is not None else None) or Wait(1.0)   # no usable hint: a short pause
        return cls(status, errcode, text, wait)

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


async def write(call: Awaitable[str]) -> str | SendResult:
    """Await one write: the id it made, or the `SendResult` its failure means (refused with the
    homeserver's reason; never left: refused, safe to retry; left and lost: unknown)."""
    try:
        return await call
    except Refusal as refusal:
        return refusal.result()
    except NotSent as error:
        return SendResult.refused(str(error))
    except Lost as error:
        return SendResult.unknown(str(error))


class Api:
    """One account on one homeserver."""

    def __init__(self, homeserver: str, *, proxy: str | None = None) -> None:
        self.homeserver = homeserver.rstrip("/")
        self.proxy = proxy
        self.token: Secret | None = None
        self.me = ""
        self._client: ClientAPI | None = None

    @property
    def client(self) -> ClientAPI:
        """mautrix's client, its session opened in the running loop on first use."""
        if self._client is None or self._client.api.session.closed:
            self._client = ClientAPI(UserID(self.me), api=HTTPAPI(self.homeserver, self._secret(),
                                                                 client_session=self._session()))
        return self._client

    def _secret(self) -> str:
        return self.token.reveal() if self.token is not None else ""

    def _session(self) -> aiohttp.ClientSession:
        context = tls.context(os.environ)
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=30.0)
        if self.proxy and self.proxy.split("://")[0].lower().startswith("socks"):
            return aiohttp.ClientSession(connector=aiohttp_socks.ProxyConnector.from_url(self.proxy, rdns=True,
                                                                                         ssl=context),
                                         timeout=timeout, middlewares=(_keep_hint,))
        return aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=context), proxy=self.proxy or None,
                                     timeout=timeout, middlewares=(_keep_hint,))

    def auth(self, token: Secret) -> None:
        self.token = token
        if self._client is not None:
            self._client.api.token = token.reveal()

    def identify(self, user_id: str) -> None:
        self.me = user_id
        if self._client is not None:
            self._client.mxid = UserID(user_id)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.api.session.close()
            self._client = None

    async def call[T](self, work: Awaitable[T], timeout: float = 45.0) -> T:
        """One library call, its failures told apart as the adapter needs them."""
        _HINT.set(None)
        try:
            async with asyncio.timeout(timeout):
                return await work
        except MatrixRequestError as error:
            raise Refusal.of(error, _HINT.get()) from None
        except ValueError as error:
            hint = _HINT.get()
            if hint is None:
                raise
            # An error answer whose body mautrix could not read (its JSON parse fails on a 5,000-digit number).
            raise Refusal.answer(hint.status, None, f"unreadable error answer: {error}", hint) from None
        except MatrixConnectionError as error:
            raise _unsent(error.__cause__, str(error)) from error
        except (aiohttp_socks.ProxyConnectionError, aiohttp_socks.ProxyError, aiohttp_socks.ProxyTimeoutError,
                aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError) as error:
            raise NotSent(f"{type(error).__name__}: {error}") from error
        except (aiohttp.ClientError, MatrixResponseError, SerializerError, TimeoutError) as error:
            raise Lost(str(error) or type(error).__name__) from error

    # --- the calls the adapter makes --------------------------------------------------------------

    async def whoami(self) -> str:
        return str((await self.call(self.client.whoami())).user_id or "")

    async def login(self, user: str, password: Secret, device_id: str | None) -> Secret:
        made = await self.call(self.client.login(identifier=UserID(user), password=password.reveal(),
                                                 device_name="Hermes Agent", device_id=device_id,
                                                 store_access_token=False))
        return Secret(str(made.access_token))

    async def authenticated_media(self) -> bool:
        """Whether the homeserver serves media at the authenticated endpoints (Matrix v1.11)."""
        try:
            return bool((await self.call(self.client.versions())).supports(SpecVersions.V111))
        except (Refusal, NotSent, Lost):
            return False

    async def sync(self, *, since: str | None, full_state: bool, wait_ms: int, timeout: float) -> Any:
        token = SyncToken(since) if since else None
        return await self.call(self.client.sync(since=token, timeout=wait_ms, full_state=full_state), timeout)

    def txn(self) -> str:
        return self.client.api.get_txn_id()

    async def send(self, room: str, kind: str, content: dict[str, Any], txn: str) -> str:
        event_type = EventType.find(kind, t_class=EventType.Class.MESSAGE)
        return str(await self.call(self.client.send_message_event(RoomID(room), event_type, Obj(**content),
                                                                      txn_id=txn)))

    async def upload(self, data: bytes, name: str, mime: str) -> str:
        return str(await self.call(self.client.upload_media(data, mime_type=mime, filename=name), 120.0))

    async def download(self, mxc: str, limit: int, *, authenticated: bool) -> bytes:
        """`main`'s capped download: mautrix's own reads the whole body, whatever its size."""
        url = self.client.api.get_download_url(mxc, authenticated=authenticated)
        headers = {"Authorization": f"Bearer {self._secret()}"} if authenticated else {}
        return await self.call(self._read(url, headers, limit), 120.0)

    async def _read(self, url: Any, headers: dict[str, str], limit: int) -> bytes:
        async with self.client.api.session.get(url, params={"allow_redirect": "true"}, headers=headers) as response:
            response.raise_for_status()
            if (response.content_length or 0) > limit:
                raise ValueError(f"the file is larger than {limit} bytes")
            parts: list[bytes] = []
            total = 0
            async for chunk in response.content.iter_chunked(_CHUNK):
                total += len(chunk)
                if total > limit:
                    raise ValueError(f"the file is larger than {limit} bytes")
                parts.append(chunk)
            return b"".join(parts)

    async def join(self, room: str) -> None:
        await self.call(self.client.join_room(RoomID(room), max_retries=0))

    async def leave(self, room: str) -> None:
        await self.call(self.client.leave_room(RoomID(room)))

    async def joined_members(self, room: str) -> dict[str, str | None]:
        members = await self.call(self.client.get_joined_members(RoomID(room)))
        return {str(user): member.displayname or None for user, member in members.items()}

    async def direct(self) -> dict[str, Any]:
        """The account's `m.direct` list; empty when it has none yet."""
        try:
            found = await self.call(self.client.get_account_data(EventType.DIRECT))
        except Refusal as refusal:
            if refusal.status == 404 or refusal.errcode == "M_NOT_FOUND":
                return {}
            raise
        return found if isinstance(found, dict) else {}

    async def set_direct(self, direct: dict[str, Any]) -> None:
        await self.call(self.client.set_account_data(EventType.DIRECT, direct))

    async def typing(self, room: str, timeout_ms: int) -> None:
        await self.call(self.client.set_typing(RoomID(room), timeout=timeout_ms))

    async def read(self, room: str, event: str) -> None:
        await self.call(self.client.set_fully_read_marker(RoomID(room), EventID(event), EventID(event)))

    async def redact(self, room: str, event: str) -> None:
        await self.call(self.client.redact(RoomID(room), EventID(event)))


def _unsent(cause: BaseException | None, text: str) -> NotSent | Lost:
    """mautrix's connection error by what aiohttp saw: a connect that failed sent nothing."""
    if isinstance(cause, aiohttp.ClientConnectorError | aiohttp.ConnectionTimeoutError):
        return NotSent(text)
    return Lost(text)


__all__ = ["Api", "Refusal", "write"]
