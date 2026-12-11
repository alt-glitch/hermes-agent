"""HTTP for the tools that reach outside the box (vendor APIs, page and image downloads), on the
standard library.

`Http` carries what every request of one call shares: the environment (proxies), the stop signal and,
for URLs a model or a page chose, the `UrlPolicy`. With a policy every hop is judged before it is
sent and every connection dials only the addresses the policy vetted at connect time (the Host header
and TLS name stay the hostname), so neither a redirect nor a DNS answer that changed since the check
can reach a private or metadata address. Vendor API calls go to fixed hosts and carry no policy.

Bodies are read up to a cap; a larger one raises `TooLarge` instead of growing in memory.
"""
from __future__ import annotations

import contextlib
import http.client
import json
import socket
import ssl
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

from hermes.model import Cancel
from hermes.tools.net._policy import Blocked, UrlPolicy

USER_AGENT = "Mozilla/5.0 (compatible; HermesAgent/1.0)"
MAX_BODY = 64 * 1024 * 1024
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_CHUNK = 65536


class HttpError(Exception):
    """A non-2xx answer. `body` is the (capped) response body, for the vendor's own message."""

    def __init__(self, status: int, reason: str, body: bytes, url: str) -> None:
        super().__init__(f"HTTP {status} {reason}".strip())
        self.status, self.reason, self.body, self.url = status, reason, body, url

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self) -> Any:
        try:
            return json.loads(self.body)
        except ValueError:
            return None

    def described(self) -> str:
        """The status line as the tools have always reported a failed download to the model."""
        kind = {3: "Redirect response", 4: "Client error", 5: "Server error"}.get(self.status // 100, "Error")
        return (f"{kind} '{self.status} {self.reason}' for url '{self.url}'\n"
                f"For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/{self.status}")


class TooLarge(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"response body exceeds {limit} bytes")
        self.limit = limit


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    headers: Mapping[str, str]          # lowercased names
    body: bytes
    url: str                            # after redirects

    def text(self) -> str:
        charset = "utf-8"
        for part in self.headers.get("content-type", "").split(";")[1:]:
            name, _, value = part.strip().partition("=")
            if name.lower() == "charset" and value:
                charset = value.strip('"')
        try:
            return self.body.decode(charset, "replace")
        except LookupError:
            return self.body.decode("utf-8", "replace")

    def json(self) -> Any:
        return json.loads(self.body)

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";")[0].strip().lower()


@dataclass(frozen=True, slots=True)
class Endpoints:
    """Where requests for a vendor's fixed origin go. The default sends each to the vendor; a caller
    (a test's stand-in) moves an origin elsewhere, paths kept:
    `{"https://api.exa.ai": "http://127.0.0.1:8080/api.exa.ai"}`."""

    rebase: Mapping[str, str] = field(default_factory=dict)

    def url(self, url: str) -> str:
        for origin, base in self.rebase.items():
            if url == origin or url.startswith(origin + "/") or url.startswith(origin + "?"):
                return base.rstrip("/") + url[len(origin):]
        return url


DIRECT = Endpoints()


@dataclass(frozen=True, slots=True)
class Part:
    """One file of a multipart form."""

    field: str
    filename: str
    data: bytes
    content_type: str = "application/octet-stream"


def multipart(fields: Mapping[str, str], files: Iterable[Part] = ()) -> tuple[bytes, str]:
    """A `multipart/form-data` body and its Content-Type."""
    boundary = uuid.uuid4().hex
    out = bytearray()
    for name, value in fields.items():
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
    for part in files:
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="{part.field}"; filename="{part.filename}"\r\n'
                f"Content-Type: {part.content_type}\r\n\r\n").encode()
        out += part.data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def _tls() -> ssl.SSLContext:
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def _is_loopback(host: str) -> bool:
    return host in ("localhost", "127.0.0.1", "::1") or host.startswith("127.")


@dataclass(frozen=True, slots=True)
class Http:
    environ: Mapping[str, str]
    policy: UrlPolicy | None = None     # set for URLs the model or a page chose
    cancel: Cancel = field(default_factory=Cancel)
    timeout: float = 30.0
    user_agent: str = USER_AGENT

    def request(self, method: str, url: str, *, headers: Mapping[str, str] | None = None,
                params: Mapping[str, Any] | None = None, body: bytes | None = None, json_body: Any = None,
                max_bytes: int = MAX_BODY, redirects: int = 5, timeout: float | None = None,
                gate: Callable[[str], None] | None = None, raise_for_status: bool = True,
                cut: bool = False) -> Response:
        """One request, following up to *redirects* hops (each judged by the policy and *gate*, which
        raises to refuse). Raises `HttpError` for a non-2xx answer, `Blocked`, `TooLarge`, `OSError`.
        *cut*: a body over *max_bytes* is cut there instead of refused (a watcher hashing a page)."""
        sent = {"User-Agent": self.user_agent, **(headers or {})}
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode()
            sent.setdefault("Content-Type", "application/json")
        if params:
            url += ("&" if urlsplit(url).query else "?") + urlencode(
                {k: v for k, v in params.items() if v is not None}, doseq=True)
        for _ in range(redirects + 1):
            self._judge(url, gate)
            status, reason, got, data = self._once(method, url, sent, body, max_bytes, timeout or self.timeout, cut)
            if status in _REDIRECTS and "location" in got and redirects:
                url = urljoin(url, got["location"])
                if status == 303 or (status in (301, 302) and method == "POST"):
                    method, body = "GET", None
                    sent = {k: v for k, v in sent.items() if k.lower() not in ("content-type", "content-length")}
                continue
            if raise_for_status and not 200 <= status < 300:
                raise HttpError(status, reason, data, url)
            return Response(status, got, data, url)
        raise HttpError(310, "too many redirects", b"", url)

    def get(self, url: str, **kwargs: Any) -> Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> Response:
        return self.request("POST", url, **kwargs)

    def download(self, url: str, dest: Path, *, max_bytes: int, headers: Mapping[str, str] | None = None,
                 timeout: float | None = None, gate: Callable[[str], None] | None = None) -> Response:
        """GET *url* into *dest* (written only when the body arrived whole and within the cap)."""
        response = self.get(url, headers=headers, max_bytes=max_bytes, timeout=timeout, gate=gate)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(response.body)
        return response

    def _judge(self, url: str, gate: Callable[[str], None] | None) -> None:
        if self.policy is not None and (refusal := self.policy.refusal(url)) is not None:
            raise Blocked(refusal, urlsplit(url).hostname or "")
        if gate is not None:
            gate(url)

    def _once(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, max_bytes: int,
              timeout: float, cut: bool = False) -> tuple[int, str, dict[str, str], bytes]:
        parts = urlsplit(url)
        connection, target = self._connection(parts.scheme.lower(), parts.hostname or "", parts.port, url, timeout)
        path = target or ((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
        try:
            with self.cancel.on_cancel(lambda: _cut(connection)):
                connection.request(method, path, body, dict(headers))
                response = connection.getresponse()
                got = {k.lower(): v for k, v in response.getheaders()}
                data = _read(response, max_bytes, cut)
            self.cancel.check()
            return response.status, response.reason, got, data
        finally:
            connection.close()

    def _connection(self, scheme: str, host: str, port: int | None, url: str,
                    timeout: float) -> tuple[http.client.HTTPConnection, str]:
        if scheme not in ("http", "https"):
            raise OSError(f"unsupported URL scheme: {scheme or '<empty>'}")
        port = port or (443 if scheme == "https" else 80)
        proxy = None if _is_loopback(host) else self._proxy(scheme, host)
        connection: http.client.HTTPConnection
        if scheme == "https":
            connection = http.client.HTTPSConnection(proxy[0] if proxy else host, proxy[1] if proxy else port,
                                                     timeout=timeout, context=_tls())
            if proxy:
                connection.set_tunnel(host, port)
        else:
            connection = http.client.HTTPConnection(proxy[0] if proxy else host, proxy[1] if proxy else port,
                                                    timeout=timeout)
        if self.policy is not None and proxy is None:
            connection._create_connection = self._dialer(scheme)  # ty: ignore[missing-attribute] -- the dial hook
        return connection, (url if proxy and scheme == "http" else "")

    def _dialer(self, scheme: str) -> Callable[..., socket.socket]:
        policy = self.policy
        assert policy is not None

        def dial(address: tuple[str, int], timeout: float | None = None, source: Any = None) -> socket.socket:
            last: OSError | None = None
            for ip in policy.dial(address[0], address[1], scheme):
                try:
                    return socket.create_connection((ip, address[1]), timeout, source)
                except OSError as error:
                    last = error
            raise last or OSError(f"no address to dial for {address[0]}")
        return dial

    def _proxy(self, scheme: str, host: str) -> tuple[str, int] | None:
        lowered = {k.lower(): v for k, v in self.environ.items() if k.lower().endswith("_proxy")}
        raw = lowered.get(f"{scheme}_proxy") or lowered.get("all_proxy")
        if not raw:
            return None
        for entry in (lowered.get("no_proxy") or "").split(","):
            entry = entry.strip().lstrip(".").lower()
            if entry == "*" or (entry and (host == entry or host.endswith("." + entry))):
                return None
        parts = urlsplit(raw if "://" in raw else f"http://{raw}")
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        return parts.hostname, parts.port or 80


def _read(response: http.client.HTTPResponse, max_bytes: int, cut: bool = False) -> bytes:
    declared = response.getheader("content-length")
    if not cut and declared and declared.isdigit() and int(declared) > max_bytes:
        raise TooLarge(max_bytes)
    out = bytearray()
    while chunk := response.read(_CHUNK):
        out += chunk
        if len(out) > max_bytes:
            if cut:
                return bytes(out[:max_bytes])
            raise TooLarge(max_bytes)
    return bytes(out)


def _cut(connection: http.client.HTTPConnection) -> None:
    sock = connection.sock
    if sock is not None:
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
