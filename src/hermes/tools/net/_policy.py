"""The SSRF guard: may a request go to this URL, and to which addresses may its connection dial.

`UrlPolicy` is parsed once per call from the profile's config and environment (never cached across
profiles). `refusal(url)` resolves the host and judges every answer through `classify`; it fails
closed on DNS errors (unless a proxy will resolve), parse errors and URLs whose authority another
client could read differently. `dial(host, port, scheme)` repeats the judgement at connect time and
returns the vetted addresses, which closes the DNS-rebinding window. `floor_blocked(url)` is the
metadata floor alone, for callers that route private URLs elsewhere but must never reach metadata.
"""
from __future__ import annotations

import enum
import ipaddress
import logging
import re
import socket
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from hermes.core.scalars import parse_bool
from hermes.tools.net._address import (
    IP,
    METADATA_HOSTNAMES,
    UNDECLARABLE,
    AddressClass,
    Network,
    classify,
    in_declared,
    parse_ip,
)

if TYPE_CHECKING:
    from hermes.core.config.store import Config

logger = logging.getLogger(__name__)

HTTP_SCHEMES = frozenset({"http", "https"})
_PROXY_VARS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")
_EDGE_WS = " \t\n\r\x0b\x0c"
_IDNA_DOTS = str.maketrans(dict.fromkeys("\u3002\uff0e\uff61", "."))  # ideographic, fullwidth, halfwidth
# HTTPS hosts that legitimately resolve into benchmark space behind local proxy infrastructure.
_TRUSTED_PRIVATE_HOSTS = frozenset({"multimedia.nt.qq.com.cn"})
_MAX_DIAL = 8
_SPACE_AFTER_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)\s+")

Resolver = Callable[[str, int | None], list[tuple[Any, ...]]]


def _getaddrinfo(host: str, port: int | None) -> list[tuple[Any, ...]]:
    return socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)


class Refusal(enum.Enum):
    SCHEME = "unsupported URL scheme"
    AMBIGUOUS = "ambiguous URL authority"
    METADATA = "cloud metadata address"
    PRIVATE = "private/internal address"
    DNS = "DNS resolution failed"


class Blocked(OSError):
    """A connection the policy refuses (raised at connect time)."""

    def __init__(self, refusal: Refusal, detail: str) -> None:
        super().__init__(f"Blocked request to {refusal.value}: {detail}")
        self.refusal = refusal


def normalize_url(url: str) -> str:
    """An ASCII-safe http(s) URL: IDNA host, non-ASCII path/query percent-encoded, a space the model
    put after `://` dropped. Other strings come back as given (stripped)."""
    raw = _SPACE_AFTER_SCHEME.sub(r"\1", url.strip())
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    if parts.scheme.lower() not in HTTP_SCHEMES:
        return raw
    netloc, host = parts.netloc, parts.hostname
    if host:
        try:
            ascii_host = host.encode("idna").decode("ascii")
        except UnicodeError:
            ascii_host = host
        if ascii_host != host:
            netloc = netloc.replace(host, ascii_host, 1)
    safe = "/%:@!$&'()*+,;="
    return urlunsplit((parts.scheme, netloc, quote(parts.path, safe=safe), quote(parts.query, safe=safe + "?"),
                       quote(parts.fragment, safe=safe + "?")))


def hostname(url: str, *, decode: bool = False) -> str:
    """The host a WHATWG client dials: IDNA-encoded, lowercased, trailing dot dropped."""
    try:
        host = urlsplit(url.strip(_EDGE_WS)).hostname or ""
    except ValueError:
        return ""
    if decode:
        host = unquote(host)
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        host = host.translate(_IDNA_DOTS)
    return host.strip().lower().rstrip(".")


def ambiguity(url: str, *, floor: bool = False) -> str | None:
    """Why another URL parser could read a different host (or port) from *url* than `urlsplit` does.
    `floor` keeps only what can move the host itself."""
    url = url.strip(_EDGE_WS)
    try:
        parts = urlsplit(url)
    except ValueError:
        return "unparseable URL"
    if parts.scheme.lower() not in HTTP_SCHEMES:
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in url):
        return "control character in URL"
    if not parts.netloc:
        return "authority not introduced by //"
    if "\\" in parts.netloc:
        return "backslash in authority"
    if floor:
        return None
    _, at, host = parts.netloc.rpartition("@")
    if at:
        return "userinfo in authority"
    if "%" in host:
        return "percent-encoding in host"
    if any(c.isspace() for c in host):
        return "whitespace in host"
    try:
        _ = parts.port
    except ValueError:
        return "invalid port"
    return None


def _fake_ranges(raw: Any) -> tuple[Network, ...]:
    entries = [raw] if isinstance(raw, str) else raw if isinstance(raw, list | tuple) else ()
    out: list[Network] = []
    for entry in entries:
        try:
            net = ipaddress.ip_network(str(entry).strip(), strict=False)
        except ValueError:
            logger.warning("Ignoring unparseable security.fake_ip_ranges entry: %r", entry)
            continue
        clash = next((r for r in UNDECLARABLE if r.version == net.version and net.overlaps(r)), None)
        if clash is not None:
            logger.warning("Ignoring security.fake_ip_ranges entry %r: it overlaps %s, which stays blocked",
                           entry, clash)
            continue
        out.append(net)
    return tuple(out)


@dataclass(frozen=True, slots=True)
class UrlPolicy:
    allow_private: bool = False
    fake_ip_ranges: tuple[Network, ...] = ()
    proxied: bool = False              # a proxy resolves names this host cannot
    resolve: Resolver = _getaddrinfo

    @classmethod
    def from_settings(cls, config: Config, environ: Mapping[str, str]) -> UrlPolicy:
        """`HERMES_ALLOW_PRIVATE_URLS` (an explicit false does not fall through), else
        `security.allow_private_urls`, else the legacy `browser.allow_private_urls`."""
        flag = (environ.get("HERMES_ALLOW_PRIVATE_URLS") or "").strip().lower()
        if flag in ("true", "1", "yes"):
            allow = True
        elif flag in ("false", "0", "no"):
            allow = False
        else:
            allow = any(parse_bool(_mapping(config.get(s)).get("allow_private_urls"), False)
                        for s in ("security", "browser"))
        return cls(allow, _fake_ranges(_mapping(config.get("security")).get("fake_ip_ranges")),
                   any(environ.get(v) for v in _PROXY_VARS))

    def _verdict(self, ip: IP, allow_private: bool) -> Refusal | None:
        kind = classify(ip)
        if kind is AddressClass.METADATA:
            return Refusal.METADATA
        if kind is AddressClass.PRIVATE and not allow_private and not in_declared(ip, self.fake_ip_ranges):
            return Refusal.PRIVATE
        return None

    def refusal(self, url: str) -> Refusal | None:
        """None when *url* may be fetched; else why not. Never raises."""
        try:
            return self._refusal(url)
        except Exception as error:  # a parse edge case must never become a bypass
            logger.warning("Blocked request — URL safety check error: %s", type(error).__name__)
            return Refusal.AMBIGUOUS

    def _refusal(self, url: str) -> Refusal | None:
        scheme = (urlsplit(url).scheme or "").strip().lower()
        if scheme not in HTTP_SCHEMES:
            return Refusal.SCHEME
        if (why := ambiguity(url)) is not None:
            logger.warning("Blocked request — ambiguous URL authority: %s", why)
            return Refusal.AMBIGUOUS
        host = hostname(url)
        if not host:
            return Refusal.AMBIGUOUS
        if host in METADATA_HOSTNAMES:
            return Refusal.METADATA
        allow = self.allow_private or (scheme == "https" and host in _TRUSTED_PRIVATE_HOSTS)
        try:
            answers = self.resolve(host, None)
        except (socket.gaierror, UnicodeError):
            return None if parse_ip(host) is None and self.proxied else Refusal.DNS
        for answer in answers:
            ip = parse_ip(str(answer[4][0]))
            if ip is None:
                return Refusal.AMBIGUOUS
            if (verdict := self._verdict(ip, allow)) is not None:
                logger.warning("Blocked request to %s: %s", verdict.value, host)
                return verdict
        return None

    def floor_blocked(self, url: str) -> bool:
        """The metadata floor alone (True also for an authority that could hide a metadata host).
        Ordinary private addresses, DNS failures and parse errors are not the floor's business."""
        try:
            if ambiguity(url, floor=True) is not None:
                return True
            host = hostname(url, decode=True)
            if not host:
                return False
            if host in METADATA_HOSTNAMES:
                return True
            literal = parse_ip(host)
            if literal is not None:
                return classify(literal) is AddressClass.METADATA
            answers = self.resolve(host, None)
        except Exception:
            return False
        return any((ip := parse_ip(str(a[4][0]))) is not None and classify(ip) is AddressClass.METADATA
                   for a in answers)

    def dial(self, host: str, port: int, scheme: str) -> list[str]:
        """The vetted addresses for a connection to *host*; raises `Blocked` when any answer is refused."""
        name = host.strip().lower().rstrip(".").strip("[]")
        if not name:
            raise Blocked(Refusal.AMBIGUOUS, "empty hostname")
        if name in METADATA_HOSTNAMES:
            raise Blocked(Refusal.METADATA, name)
        allow = self.allow_private or (scheme == "https" and name in _TRUSTED_PRIVATE_HOSTS)
        try:
            answers = self.resolve(name, port)
        except (socket.gaierror, UnicodeError) as error:
            raise Blocked(Refusal.DNS, name) from error
        vetted: list[str] = []
        for answer in answers:
            text = str(answer[4][0]).split("%", 1)[0]
            ip = parse_ip(text)
            if ip is None:
                raise Blocked(Refusal.AMBIGUOUS, f"unparseable address for {name}")
            if (verdict := self._verdict(ip, allow)) is not None:
                raise Blocked(verdict, f"{name} -> {text}")
            if text not in vetted and len(vetted) < _MAX_DIAL:
                vetted.append(text)
        if not vetted:
            raise Blocked(Refusal.DNS, f"no addresses for {name}")
        return vetted


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}
