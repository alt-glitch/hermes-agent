"""Which URLs the browser may open, and where a URL sends a call (TS18: every answer comes from
`hermes.tools.net`'s one classifier, through `UrlPolicy`).

Floors, in order: a URL carrying a credential; the cloud-metadata floor (refused on every backend, a
local Chromium on a cloud VM still reaches the host's metadata service); a private address unless the
browser runs here, the call runs on the hybrid local sidecar, or private URLs are allowed; then the
user's website blocklist.

Raw CDP calls get the same floors over every URL literal their params carry.
"""

import ipaddress
import re
import socket
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.tools.net import (
    AddressClass,
    Refusal,
    UrlPolicy,
    WebsitePolicy,
    classify,
    hostname,
    normalize_url,
    url_carries_secret,
)
from hermes.tools.net import parse_ip as _parse_ip

if TYPE_CHECKING:
    from hermes.core.config.store import Config

SECRET = "Blocked: URL contains what appears to be an API key or token. Secrets must not be sent in URLs."
METADATA = "Blocked: URL targets a cloud metadata endpoint"
PRIVATE = "Blocked: URL targets a private or internal address"

# What browser_exec scans its code for: every http(s) literal up to a quote, space, backslash or `)`.
CODE_URL = re.compile(r"https?://[^\s'\"\\)]+", re.IGNORECASE)
_LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".internal")
_METADATA_HOSTS = frozenset({"metadata.google.internal", "metadata.goog"})
# A literal in free text: one bracketed IPv6 host may sit inside; it ends at a quote, space, `)`, `]` or `<>`.
_BODY = r"(?:[^\s'\"`)\[\]<>]|\[[^\s'\"`)\[\]<>]*\])+"
_ABSOLUTE = re.compile(r"https?://" + _BODY, re.IGNORECASE)
_EITHER = re.compile(r"(?:https?://|(?<![\w:/\\])[/\\]{2,}(?=[^/\\\s]))" + _BODY, re.IGNORECASE)
_USERINFO_TAIL = re.compile(r"[^\s'\"`/?#\\]*@")
_HEAD = re.compile(r"(?:https?:)?[/\\]+", re.IGNORECASE)
_BODY_ONLY = re.compile(_BODY)
_NUMERIC_HOST = re.compile(r"[0-9a-fx.]+")


@dataclass(frozen=True, slots=True)
class Refused:
    error: str
    block: dict[str, str] | None = None     # the website-policy rule that matched


@dataclass(frozen=True, slots=True)
class Gate:
    """The URL floors of one call. `local` is the backend's own answer (browser and terminal here)."""

    policy: UrlPolicy
    website: WebsitePolicy
    local: bool

    def refusal(self, url: str, *, sidecar: bool = False) -> Refused | None:
        """None when *url* may be opened; *sidecar* (the hybrid local browser serves it) relaxes only the
        private-address floor, never the metadata one."""
        if url_carries_secret(url):
            return Refused(SECRET)
        url = normalize_url(url)
        if url_carries_secret(url):
            return Refused(SECRET)
        if self.policy.floor_blocked(url):
            return Refused(METADATA)
        if not (self.local or sidecar) and self.policy.refusal(url) is not None:
            return Refused(PRIVATE)
        if (block := self.website.check(url)) is not None:
            return Refused(block.message, {"host": block.host, "rule": block.rule, "source": block.source})
        return None

    def is_private(self, url: str) -> bool:
        """Routing oracle: the URL's host is, or resolves to, a non-public address. A DNS failure is not
        private (the configured backend reports it); a declared fake-ip is not (the name is public)."""
        host = hostname(url)
        if not host:
            return False
        if host == "localhost" or host.endswith(_LOCAL_SUFFIXES):
            return True
        strict = replace(self.policy, allow_private=False, proxied=False)
        return strict.refusal(url) in (Refusal.PRIVATE, Refusal.METADATA)

    def blocked(self, url: str) -> bool:
        """The SSRF floor a raw CDP call is held to: metadata, or anything the guard refuses."""
        return self.policy.floor_blocked(url) or self.policy.refusal(url) is not None


def judge(url: str, config: Config, environ: Mapping[str, str], home: Path, *,
          local: bool) -> tuple[str, Refused | None]:
    """*url* normalised as the browser requests it, and browser_exec's refusal of it (None: it may be opened).
    *local*: the browser runs on this machine, so a private address is reachable (the metadata floor holds)."""
    gate = Gate(UrlPolicy.from_settings(config, environ), WebsitePolicy.load(config.user, home), local)
    return normalize_url(url), gate.refusal(url)


def url_literals(text: Any, *, relative: bool = False) -> list[str]:
    """Every http(s) literal in *text* (and with *relative*, each `//host` one). A literal cut inside its
    authority with an `@` ahead (`http://x)@host/`) is also given as the host a browser reads after it."""
    if not isinstance(text, str):
        return []
    found: list[str] = []
    for match in (_EITHER if relative else _ABSOLUTE).finditer(text):
        literal = match.group()
        found.append(literal)
        head = _HEAD.match(literal)
        if head is None or any(c in "/?#\\" for c in literal[head.end():]):
            continue
        tail = _USERINFO_TAIL.match(text, match.end())
        rest = _BODY_ONLY.match(text, tail.end()) if tail else None
        if rest:
            found.append(head.group() + rest.group())
    return [f.rstrip(".,;") for f in found]


def literal_targets_metadata(literal: str, policy: UrlPolicy) -> bool:
    """A scheme-relative literal is judged by its own host and never resolved (a `//TODO` costs no DNS)."""
    if not literal.startswith(("/", "\\")):
        return policy.floor_blocked(literal)
    url = "http://" + literal.lstrip("/\\").replace("\\", "/")
    host = hostname(url, decode=True)
    if any(ord(c) < 0x20 for c in url):
        return True
    ip = _parse_ip(host)
    if ip is None and _NUMERIC_HOST.fullmatch(host or "-"):
        try:  # decimal, hex, octal or short IPv4 spellings, read the way browsers read them
            ip = ipaddress.IPv4Address(socket.inet_aton(host))
        except (OSError, ValueError):
            ip = None
    return host in _METADATA_HOSTS or (ip is not None and classify(ip) is AddressClass.METADATA)
