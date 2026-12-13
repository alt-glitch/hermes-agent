"""HTTP for adapters, on httpx: one request, one answer, and what went wrong told apart.

Most platforms are an HTTPS JSON API plus a WebSocket or a webhook. `Web.request` sends one request
and returns the platform's answer whatever its status, so each adapter reads its own error shapes.
What cannot be an answer is raised: the request never left (`NotSent`, safe to retry: nothing
happened) or it left and no answer came (`Lost`: a write's fate is unknown, which an adapter reports
as `SendResult.unknown`). `lines` reads a streamed response (server-sent events, JSON lines) line by
line. Proxies come from the adapter's settings, never the environment; TLS trusts the machine's store
(`core.tls`).

httpx is the client `main`'s adapters for Signal, ntfy, BlueBubbles, Buzz, Photon, A2A and WhatsApp
Cloud used. `main`'s LINE, Mattermost, SMS and WhatsApp-bridge adapters used aiohttp's client only
because httpx was not yet a dependency when they were written ("Mattermost needs no extra deps (uses
aiohttp)", cd67f60e01); here httpx is a base dependency, so every adapter uses the one client and
aiohttp stays the gateway's server, as on `main`.

A `Web` owns one `httpx.AsyncClient`, made at its first request on the running loop; `aclose` (or
`async with`) closes it, and a later request makes a new one.
"""

import json
import os
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Self

import httpx

from hermes.core import tls
from hermes.gateway.types import SendResult, Wait

_REDIRECTS = 5
# The request never reached the server: no connection, no proxy tunnel, a pool slot never came, or
# httpx refused to build it (an empty header value). Everything else after sending began is `Lost`.
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError,
             httpx.UnsupportedProtocol, httpx.LocalProtocolError)


class NotSent(Exception):
    """The request did not reach the server (connect failed): nothing happened."""


class Lost(Exception):
    """The request was sent and no answer came: it may have happened."""


@dataclass(frozen=True, slots=True)
class Reply:
    """A server's answer. `headers` keys are lowercase."""

    status: int
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    def json(self) -> Any:
        """The body as JSON, or None when it is not JSON."""
        try:
            return json.loads(self.body or b"null")
        except ValueError:
            return None

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    @property
    def retry_after(self) -> Wait | None:
        return Wait.parse(self.headers.get("retry-after"))

    def refused(self, error: str | None = None, *, gone: bool = False) -> SendResult:
        """This answer as a refused write: a 429 carries its wait."""
        detail = error or f"HTTP {self.status}: {self.text[:300]}"
        return SendResult.refused(detail, retry_after=self.retry_after if self.status == 429 else None, gone=gone)


type Files = Mapping[str, tuple[str, bytes, str]]
"""Multipart file fields: name -> (filename, data, content type)."""


class Web:
    """Requests to one service. *base* is prefixed to relative paths; *headers* go with every
    request (an `Authorization`); *proxy* is a proxy URL for every request."""

    def __init__(self, base: str = "", *, headers: Mapping[str, str] | None = None, proxy: str | None = None,
                 timeout: float = 20.0, verify: bool = True) -> None:
        self.base = base.rstrip("/")
        self.headers = dict(headers or {})
        self.proxy = proxy or None
        self.timeout = timeout
        self.verify = verify
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, kind: type[BaseException] | None, error: BaseException | None,
                        trace: TracebackType | None) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the connections; a later request opens new ones."""
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    def url(self, url: str) -> str:
        """An absolute URL overrides the base. A URL in the query does not."""
        return url if httpx.URL(url).is_absolute_url else f"{self.base}{url}"

    async def request(self, method: str, url: str, *, json_body: Any = None, form: Mapping[str, str] | None = None,
                      files: Files | None = None, body: bytes | None = None, content_type: str | None = None,
                      headers: Mapping[str, str] | None = None, timeout: float | None = None,
                      limit: int | None = None, follow: bool = False) -> Reply:
        """One request. Exactly one of *json_body*, *form* (urlencoded, or multipart with *files*)
        or *body* is the payload. *limit* caps the bytes read (`ValueError` past it); *follow*
        follows redirects (httpx does not carry an `Authorization` header to another origin)."""
        request = self._build(method, url, json_body=json_body, form=form, files=files, body=body,
                              content_type=content_type, headers=headers, timeout=timeout)
        client = self._open()
        try:
            response = await client.send(request, stream=True, follow_redirects=follow)
        except _NOT_SENT as error:
            raise NotSent(f"{method} {request.url.host}: {type(error).__name__}: {error}") from None
        except (httpx.TransportError, httpx.TooManyRedirects) as error:
            raise Lost(f"{method} {request.url.path}: {type(error).__name__}") from None
        try:
            data = await _read(response, limit)
        except httpx.TransportError as error:
            raise Lost(f"{method} {request.url.path}: {type(error).__name__}") from None
        finally:
            await response.aclose()
        return Reply(response.status_code, dict(response.headers.items()), data)

    async def download(self, url: str, limit: int, *, headers: Mapping[str, str] | None = None,
                       timeout: float = 60.0) -> bytes:
        """GET a file, following redirects, refusing more than *limit* bytes (`ValueError`)."""
        reply = await self.request("GET", url, headers=headers, timeout=timeout, limit=limit, follow=True)
        if not reply.ok:
            raise Lost(f"download failed: HTTP {reply.status}")
        return reply.body

    async def lines(self, method: str, url: str, *, headers: Mapping[str, str] | None = None,
                    json_body: Any = None, timeout: float = 90.0) -> AsyncIterator[str]:
        """Each line of a streamed response as it arrives (without its line break, blank lines
        included); ends when the server closes. A non-2xx answer raises `Lost` with its status; a
        stalled stream (nothing for *timeout* seconds) raises `Lost`."""
        request = self._build(method, url, json_body=json_body, headers=headers, timeout=timeout)
        client = self._open()
        try:
            response = await client.send(request, stream=True)
        except _NOT_SENT as error:
            raise NotSent(f"{method} {request.url.host}: {type(error).__name__}: {error}") from None
        except httpx.TransportError as error:
            raise Lost(f"stream: {type(error).__name__}") from None
        try:
            if response.status_code // 100 != 2:
                head = await _read(response, 300, cut=True)
                raise Lost(f"HTTP {response.status_code}: {head.decode('utf-8', 'replace')}")
            async for line in response.aiter_lines():
                yield line
        except httpx.TransportError as error:
            raise Lost(f"stream: {type(error).__name__}") from None
        finally:
            await response.aclose()

    def _open(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                headers=self.headers, proxy=self.proxy, timeout=self.timeout, max_redirects=_REDIRECTS,
                verify=tls.context(os.environ, verify=self.verify), trust_env=False)
        return self._client

    def _build(self, method: str, url: str, *, json_body: Any = None, form: Mapping[str, str] | None = None,
               files: Files | None = None, body: bytes | None = None, content_type: str | None = None,
               headers: Mapping[str, str] | None = None, timeout: float | None = None) -> httpx.Request:
        sent = dict(headers or {})
        if content_type is not None:
            sent["Content-Type"] = content_type
        fields = {name: value if isinstance(value, str) else json.dumps(value) for name, value in (form or {}).items()}
        return self._open().build_request(
            method, self.url(url), headers=sent, timeout=timeout or self.timeout,
            content=body, json=json_body if body is None else None,
            data=fields if body is None and json_body is None and form is not None else None,
            files=dict(files) if body is None and json_body is None and files else None)


async def _read(response: httpx.Response, limit: int | None, *, cut: bool = False) -> bytes:
    """The body, at most *limit* bytes: past it `ValueError`, or (with *cut*) the first *limit* bytes."""
    if limit is None:
        return await response.aread()
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            if cut:
                return b"".join(chunks)[:limit]
            raise ValueError(f"the file is larger than {limit} bytes")
    return b"".join(chunks)


async def write(call: Any) -> Reply | SendResult:
    """Await one write request: its `Reply`, or the `SendResult` its failure to answer means
    (never left: REFUSED; left and lost: UNKNOWN)."""
    try:
        return await call
    except NotSent as error:
        return SendResult.refused(str(error))
    except Lost as error:
        return SendResult.unknown(str(error))
