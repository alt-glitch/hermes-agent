"""HTTP for adapters, with the standard library: one request, one answer, and what went wrong told apart.

Most platforms are an HTTPS JSON API plus a WebSocket or a webhook. `Web.request` sends one request
in a worker thread and returns the platform's answer whatever its status, so each adapter reads its
own error shapes. What cannot be an answer is raised: the request never left (`NotSent`, safe to
retry: nothing happened) or it left and no answer came (`Lost`: a write's fate is unknown, which an
adapter reports as `SendResult.unknown`). `lines` reads a streamed response (server-sent events,
JSON lines) line by line. Proxies come from the adapter's settings; TLS uses certifi's bundle.
"""
from __future__ import annotations

import asyncio
import contextlib
import http.client
import json
import ssl
import threading
import urllib.parse
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.gateway.types import SendResult, Wait

_REDIRECTS = 5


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
    request (an `Authorization`); *proxy* is an `http://host:port` proxy for every request."""

    def __init__(self, base: str = "", *, headers: Mapping[str, str] | None = None, proxy: str | None = None,
                 timeout: float = 20.0, verify: bool = True) -> None:
        self.base = base.rstrip("/")
        self.headers = dict(headers or {})
        self.proxy = urllib.parse.urlsplit(proxy) if proxy else None
        self.timeout = timeout
        self.verify = verify
        self._context: ssl.SSLContext | None = None

    def url(self, path: str) -> str:
        return path if "://" in path else f"{self.base}{path}"

    async def request(self, method: str, path: str, *, json_body: Any = None, form: Mapping[str, str] | None = None,
                      files: Files | None = None, body: bytes | None = None, content_type: str | None = None,
                      headers: Mapping[str, str] | None = None, timeout: float | None = None,
                      limit: int | None = None, follow: bool = False) -> Reply:
        """One request. Exactly one of *json_body*, *form* (urlencoded, or multipart with *files*)
        or *body* is the payload. *limit* caps the bytes read (`ValueError` past it); *follow*
        follows redirects (an `Authorization` header is not carried to another host)."""
        payload, kind = _payload(json_body, form, files, body, content_type)
        sent = {**self.headers, **(headers or {})}
        if kind:
            sent["Content-Type"] = kind
        return await asyncio.to_thread(self._request, method, self.url(path), payload, sent,
                                       timeout or self.timeout, limit, follow)

    async def download(self, path: str, limit: int, *, headers: Mapping[str, str] | None = None,
                       timeout: float = 60.0) -> bytes:
        """GET a file, following redirects, refusing more than *limit* bytes (`ValueError`)."""
        reply = await self.request("GET", path, headers=headers, timeout=timeout, limit=limit, follow=True)
        if not reply.ok:
            raise Lost(f"download failed: HTTP {reply.status}")
        return reply.body

    async def lines(self, method: str, path: str, *, headers: Mapping[str, str] | None = None,
                    json_body: Any = None, timeout: float = 90.0) -> AsyncIterator[str]:
        """Each line of a streamed response as it arrives (without its line break); ends when the
        server closes. A non-2xx answer raises `Lost` with its status; a stalled stream (nothing for
        *timeout* seconds) raises `Lost`."""
        payload, kind = _payload(json_body, None, None, None, None)
        sent = {**self.headers, **(headers or {})}
        if kind:
            sent["Content-Type"] = kind
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | BaseException | None] = asyncio.Queue()
        stop = threading.Event()
        holder: list[http.client.HTTPConnection] = []

        def put(item: str | BaseException | None) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, item)

        def run() -> None:
            try:
                conn = self._connection(urllib.parse.urlsplit(self.url(path)), timeout)
                holder.append(conn)
                response = self._send(conn, method, self.url(path), payload, sent)
                if response.status // 100 != 2:
                    put(Lost(f"HTTP {response.status}: {response.read(300).decode('utf-8', 'replace')}"))
                    return
                while not stop.is_set():
                    raw = response.readline()
                    if not raw:
                        break
                    put(raw.decode("utf-8", "replace").rstrip("\r\n"))
                put(None)
            except NotSent as error:
                put(error)
            except (OSError, http.client.HTTPException) as error:
                put(None if stop.is_set() else Lost(f"stream: {type(error).__name__}"))

        worker = threading.Thread(target=run, daemon=True, name="hermes-web-lines")
        worker.start()
        try:
            while (item := await queue.get()) is not None:
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            stop.set()
            for conn in holder:
                with contextlib.suppress(Exception):
                    if conn.sock is not None:
                        conn.sock.shutdown(2)
                    conn.close()

    # --- the blocking side ------------------------------------------------------------------------

    def _request(self, method: str, url: str, payload: bytes | None, headers: dict[str, str], timeout: float,
                 limit: int | None, follow: bool) -> Reply:
        for _ in range(_REDIRECTS + 1):
            parts = urllib.parse.urlsplit(url)
            conn = self._connection(parts, timeout)
            try:
                response = self._send(conn, method, url, payload, headers)
                try:
                    data = response.read() if limit is None else response.read(limit + 1)
                except (TimeoutError, ConnectionError, http.client.HTTPException, OSError) as error:
                    raise Lost(f"{method} {parts.path}: {type(error).__name__}") from None
                answer = {key.lower(): value for key, value in response.getheaders()}
            finally:
                conn.close()
            if follow and response.status in (301, 302, 303, 307, 308) and answer.get("location"):
                target = urllib.parse.urljoin(url, answer["location"])
                if urllib.parse.urlsplit(target).netloc != parts.netloc:
                    headers = {k: v for k, v in headers.items() if k.lower() != "authorization"}
                url, method, payload = target, ("GET" if response.status == 303 else method), payload
                continue
            if limit is not None and len(data) > limit:
                raise ValueError(f"the file is larger than {limit} bytes")
            return Reply(response.status, answer, data)
        raise Lost(f"{method}: too many redirects")

    def _send(self, conn: http.client.HTTPConnection, method: str, url: str, payload: bytes | None,
              headers: Mapping[str, str]) -> http.client.HTTPResponse:
        parts = urllib.parse.urlsplit(url)
        try:
            conn.connect()
        except OSError as error:
            conn.close()
            raise NotSent(f"{method} {parts.netloc}: {type(error).__name__}: {error}") from None
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        if self.proxy is not None and parts.scheme == "http":
            target = url   # a plain-HTTP proxy takes the absolute URL
        try:
            conn.request(method, target, body=payload, headers=dict(headers))
            return conn.getresponse()
        except (TimeoutError, ConnectionError, http.client.HTTPException, OSError) as error:
            conn.close()
            raise Lost(f"{method} {parts.path}: {type(error).__name__}") from None

    def _connection(self, parts: urllib.parse.SplitResult, timeout: float) -> http.client.HTTPConnection:
        host = parts.hostname or "localhost"
        secure = parts.scheme in ("https", "wss")
        port = parts.port or (443 if secure else 80)
        if self.proxy is not None and self.proxy.hostname:
            proxy_port = self.proxy.port or 8080
            if not secure:
                return http.client.HTTPConnection(self.proxy.hostname, proxy_port, timeout=timeout)
            conn = http.client.HTTPSConnection(self.proxy.hostname, proxy_port, timeout=timeout, context=self._ssl())
            conn.set_tunnel(host, port)
            return conn
        if secure:
            return http.client.HTTPSConnection(host, port, timeout=timeout, context=self._ssl())
        return http.client.HTTPConnection(host, port, timeout=timeout)

    def _ssl(self) -> ssl.SSLContext:
        if self._context is None:
            if not self.verify:
                context = ssl.create_default_context()
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
                self._context = context
                return context
            try:
                import certifi

                self._context = ssl.create_default_context(cafile=certifi.where())
            except ImportError:
                self._context = ssl.create_default_context()
        return self._context


def _payload(json_body: Any, form: Mapping[str, str] | None, files: Files | None, body: bytes | None,
             content_type: str | None) -> tuple[bytes | None, str | None]:
    if body is not None:
        return body, content_type
    if json_body is not None:
        return json.dumps(json_body).encode(), "application/json"
    if files:
        return multipart(form or {}, files)
    if form is not None:
        return urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
    return None, None


def multipart(fields: Mapping[str, Any], files: Files) -> tuple[bytes, str]:
    """A `multipart/form-data` body: each field a part (objects as JSON), each file a part."""
    boundary = "hermes" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for name, value in fields.items():
        text = value if isinstance(value, str) else json.dumps(value)
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{text}\r\n'.encode())
    for name, (filename, data, kind) in files.items():
        safe = filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{safe}"\r\n'
                      f"Content-Type: {kind or 'application/octet-stream'}\r\n\r\n".encode() + data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


async def write(call: Any) -> Reply | SendResult:
    """Await one write request: its `Reply`, or the `SendResult` its failure to answer means
    (never left: REFUSED; left and lost: UNKNOWN)."""
    try:
        return await call
    except NotSent as error:
        return SendResult.refused(str(error))
    except Lost as error:
        return SendResult.unknown(str(error))
