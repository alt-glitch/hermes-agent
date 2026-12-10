"""The one notion of "same endpoint" for the model stack.

A base URL is parsed once, where it enters (config, env, CLI flag, pool row), into an
``Endpoint``. Two spellings are the same endpoint iff their ``Endpoint`` values are equal:
scheme and host compare case-insensitively (IDNA hosts as punycode), a default port equals
no port, a trailing slash and an empty query or fragment are ignored. The path keeps its case
(RFC 3986: paths are case-sensitive).

This module stands in for ``hermes_core.endpoint`` until the kernel lands; then it becomes an
import of the kernel type.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_LOCAL_SUFFIXES = (".local", ".docker.internal", ".containers.internal", ".lima.internal")
_TAILSCALE_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")


@dataclass(frozen=True, slots=True)
class Endpoint:
    scheme: str
    host: str
    port: int | None  # None when the URL names the scheme's default port or none at all
    path: str  # "" or "/..." without a trailing slash

    @classmethod
    def parse(cls, url: str) -> Endpoint | None:
        """The endpoint a base URL names, or None when *url* is not an absolute http(s) URL."""
        text = (url or "").strip()
        if not text:
            return None
        try:
            parts = urlsplit(text)
            port = parts.port
        except ValueError:
            return None
        scheme = parts.scheme.lower()
        if scheme not in _DEFAULT_PORTS or not parts.hostname:
            return None
        host = parts.hostname.rstrip(".")
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            host = host.lower()
        if port == _DEFAULT_PORTS[scheme]:
            port = None
        return cls(scheme, host, port, parts.path.rstrip("/"))

    @property
    def origin(self) -> str:
        """``scheme://host[:port]``: the unit a credential is bound to."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{self.scheme}://{host}" + (f":{self.port}" if self.port is not None else "")

    @property
    def url(self) -> str:
        """The canonical spelling: what is stored and compared, never re-parsed by callers."""
        return self.origin + self.path

    def is_local(self) -> bool:
        """A host on this machine or its private network: loopback, container-internal DNS,
        unqualified names, ``.local``, RFC 1918, link-local and Tailscale CGNAT. Local servers get
        longer timeouts and capability probes that a hosted API never needs."""
        host = self.host
        if host in _LOCAL_HOSTS or host.endswith(_LOCAL_SUFFIXES) or ("." not in host and ":" not in host):
            return True
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            return False
        return (addr.is_private or addr.is_loopback or addr.is_link_local
                or (isinstance(addr, ipaddress.IPv4Address) and addr in _TAILSCALE_CGNAT))

    def __str__(self) -> str:
        return self.url


def same_endpoint(a: str | None, b: str | None) -> bool:
    """True when two base-URL strings name the same endpoint (both must parse)."""
    ea, eb = Endpoint.parse(a or ""), Endpoint.parse(b or "")
    return ea is not None and ea == eb


def is_local_url(url: str | None) -> bool:
    """``Endpoint.is_local`` for a raw string; a scheme-less ``host:port`` is read as http."""
    text = (url or "").strip()
    parsed = Endpoint.parse(text if "://" in text else f"http://{text}") if text else None
    return parsed is not None and parsed.is_local()


def canonical_url(url: str | None) -> str:
    """The canonical spelling of *url*, or the stripped input when it does not parse."""
    parsed = Endpoint.parse(url or "")
    return parsed.url if parsed else (url or "").strip().rstrip("/")
