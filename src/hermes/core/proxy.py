"""Which proxy a connection uses, read from an environment mapping (`main`'s `agent/proxy_bypass.py` and
`utils/env.py`): the generic variables, their normalisation, and whether `NO_PROXY` exempts a host.

`NO_PROXY` / `no_proxy` entries (comma or space separated) match a target host when the entry is `*`, the
host itself, a domain the host is in (`example.com`, `.example.com`, `*.example.com` all mean the apex and
its subdomains), an IP literal or a CIDR range holding the host's IP, each optionally with `:port` (then
the port must match too). The stdlib's `proxy_bypass_environment` knows none of the CIDR or `*.` forms.
"""

import ipaddress
import re
from collections.abc import Iterable, Mapping
from typing import Final
from urllib.parse import urlsplit

KEYS: Final = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy")
"""The generic proxy variables, in the order the first set one wins."""


def first(environ: Mapping[str, str]) -> str:
    """The first non-blank of `KEYS` in *environ*, stripped, or ""."""
    return next((value for key in KEYS if (value := (environ.get(key) or "").strip())), "")


def normalize(url: str | None) -> str | None:
    """A proxy URL as the HTTP clients take it: `socks://` is `socks5://` (what WSL and Clash export), a bare
    `host:port` is `http://host:port` (as curl and httpx read the variable); None for nothing."""
    candidate = (url or "").strip()
    if candidate.lower().startswith("socks://"):
        return f"socks5://{candidate[len('socks://'):]}"
    if candidate and "://" not in candidate:
        return f"http://{candidate}"
    return candidate or None


def host_port(value: str) -> tuple[str, int | None]:
    """`(host, port)` of a URL (scheme optional: `//host/path`), `[v6]:port`, `host:port` or a bare host; the
    host lowercased without a trailing dot. A port that does not parse is dropped, never raised."""
    raw = value.strip()
    if not raw:
        return "", None
    if "://" in raw or raw.startswith("//"):
        parts = urlsplit(raw)
        try:
            port = parts.port
        except ValueError:
            port = None
        host = parts.hostname or ""
    elif raw.startswith("[") and "]" in raw:
        host, _, rest = raw[1:].partition("]")
        port = int(rest[1:]) if rest.startswith(":") and rest[1:].isdigit() else None
    elif raw.count(":") == 1 and raw.rpartition(":")[2].isdigit():
        host, _, digits = raw.rpartition(":")
        port = int(digits)
    else:
        host, port = raw.strip("[]"), None
    return host.lower().rstrip("."), port


def entries(environ: Mapping[str, str]) -> list[str]:
    """The `NO_PROXY` and `no_proxy` entries of *environ*, in that order."""
    joined = ",".join(environ.get(key, "") for key in ("NO_PROXY", "no_proxy"))
    return [part for part in re.split(r"[\s,]+", joined.strip()) if part]


def _address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(value)
    except ValueError:
        return None


def _network(value: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    try:
        return ipaddress.ip_network(value, strict=False)
    except ValueError:
        return None


def matches(entry: str, host: str, port: int | None = None) -> bool:
    """Whether one `NO_PROXY` *entry* exempts *host* (and *port*)."""
    token = entry.strip().lower()
    if not token:
        return False
    if token == "*":
        return True
    token_host, token_port = host_port(token)
    if not token_host or (token_port is not None and token_port != port):
        return False
    network = _network(token_host)
    if network is not None:   # a CIDR range, or an IP literal (a /32 or /128)
        address = _address(host)
        return address is not None and address in network
    suffix = token_host.removeprefix("*").removeprefix(".")
    return host == suffix or host.endswith(f".{suffix}")


def bypassed(hosts: Iterable[str], environ: Mapping[str, str]) -> bool:
    """Whether `NO_PROXY` in *environ* exempts any of *hosts* (URLs, `host:port` or bare hosts)."""
    found = entries(environ)
    if not found:
        return False
    targets = [host_port(str(value)) for value in hosts]
    return any(host and any(matches(entry, host, port) for entry in found) for host, port in targets)
