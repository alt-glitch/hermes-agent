"""The Telegram Bot API over HTTPS, with the standard library: one call, one parsed answer.

`call` sends `POST <base>/bot<token>/<method>` with a JSON body and returns the API's envelope.
What can go wrong is told apart for the caller: the request never left (`NotSent`: safe to retry),
it left and no answer came (`Lost`: a write's fate is unknown), or the API answered with an error
(`Refused`, carrying `error_code`, `description` and `parameters.retry_after`). Proxies come from
`TELEGRAM_PROXY`, else the profile's `HTTPS_PROXY`; TLS uses certifi's bundle when present.
"""
from __future__ import annotations

import asyncio
import http.client
import json
import ssl
import urllib.parse
from dataclasses import dataclass
from typing import Any


class NotSent(Exception):
    """The request did not reach the API (connect failed): nothing happened."""


class Lost(Exception):
    """The request was sent and no answer came: it may have happened."""


@dataclass(frozen=True, slots=True)
class Refused(Exception):
    code: int
    description: str
    retry_after: Any = None

    def __str__(self) -> str:
        return f"{self.code}: {self.description}"


class Bot:
    def __init__(self, token: str, base_url: str = "https://api.telegram.org", proxy: str | None = None) -> None:
        self.token = token
        self.base = urllib.parse.urlsplit(base_url.rstrip("/"))
        self.proxy = urllib.parse.urlsplit(proxy) if proxy else None
        self._context: ssl.SSLContext | None = None

    async def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 20.0) -> Any:
        return await asyncio.to_thread(self._call, method, params or {}, timeout)

    async def download(self, file_path: str, limit: int, *, timeout: float = 60.0) -> bytes:
        return await asyncio.to_thread(self._download, file_path, limit, timeout)

    def _connection(self, timeout: float) -> http.client.HTTPConnection:
        host = self.base.hostname or "api.telegram.org"
        secure = self.base.scheme == "https"
        port = self.base.port or (443 if secure else 80)
        if self.proxy is not None and self.proxy.hostname:
            conn: http.client.HTTPConnection = (
                http.client.HTTPSConnection(self.proxy.hostname, self.proxy.port or 8080, timeout=timeout,
                                            context=self._ssl()) if secure else
                http.client.HTTPConnection(self.proxy.hostname, self.proxy.port or 8080, timeout=timeout))
            if secure:
                conn.set_tunnel(host, port)
            return conn
        if secure:
            return http.client.HTTPSConnection(host, port, timeout=timeout, context=self._ssl())
        return http.client.HTTPConnection(host, port, timeout=timeout)

    def _ssl(self) -> ssl.SSLContext:
        if self._context is None:
            try:
                import certifi

                self._context = ssl.create_default_context(cafile=certifi.where())
            except ImportError:
                self._context = ssl.create_default_context()
        return self._context

    def _call(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        conn = self._connection(timeout)
        path = f"{self.base.path}/bot{self.token}/{method}"
        body = json.dumps(params).encode()
        try:
            conn.connect()
        except OSError as error:
            conn.close()
            raise NotSent(f"{method}: {type(error).__name__}") from None
        try:
            conn.request("POST", path, body=body, headers={"Content-Type": "application/json"})
            response = conn.getresponse()
            raw = response.read()
        except (TimeoutError, ConnectionError, http.client.HTTPException, OSError) as error:
            raise Lost(f"{method}: {type(error).__name__}") from None
        finally:
            conn.close()
        try:
            envelope = json.loads(raw)
        except ValueError:
            raise Refused(response.status, f"not JSON (HTTP {response.status})") from None
        if not envelope.get("ok"):
            parameters = envelope.get("parameters") or {}
            raise Refused(int(envelope.get("error_code") or response.status), str(envelope.get("description", "")),
                          parameters.get("retry_after"))
        return envelope.get("result")

    def _download(self, file_path: str, limit: int, timeout: float) -> bytes:
        conn = self._connection(timeout)
        try:
            conn.request("GET", f"{self.base.path}/file/bot{self.token}/{urllib.parse.quote(file_path)}")
            response = conn.getresponse()
            if response.status != 200:
                raise Refused(response.status, "file download failed")
            data = response.read(limit + 1)
        except OSError as error:
            raise Lost(f"download: {type(error).__name__}") from None
        finally:
            conn.close()
        if len(data) > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        return data
