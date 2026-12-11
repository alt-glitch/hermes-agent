"""One classifier for "where does this address deliver": public, private/internal, or the cloud
metadata floor (TS18). Every URL consumer (the SSRF guard, connect-time pinning, redirects, browser
routing) asks `classify`; routing and blocking are policies over its answer.

IPv6 wrappers that deliver to an IPv4 address are judged by the IPv4 they carry: IPv4-mapped
(`::ffff:a.b.c.d`), IPv4-translated (`::ffff:0:a.b.c.d`) and the NAT64 well-known prefix
(`64:ff9b::a.b.c.d`). The metadata floor also reads 6to4, Teredo, IPv4-compatible and local-use
NAT64 forms; those blocks are private or reserved anyway, so they never pass as public.
"""
from __future__ import annotations

import enum
import ipaddress
from typing import Final

IP = ipaddress.IPv4Address | ipaddress.IPv6Address
Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class AddressClass(enum.Enum):
    PUBLIC = "public"
    PRIVATE = "private"        # loopback, RFC 1918, CGNAT, link-local, reserved, multicast, special-use
    METADATA = "metadata"      # cloud credential endpoints: refused whatever the user allows


METADATA_HOSTNAMES: Final = frozenset({"metadata.google.internal", "metadata.goog"})
_METADATA_V4: Final = ("169.254.169.254", "169.254.170.2", "169.254.169.253", "100.100.100.200")
_METADATA_IPS: Final = frozenset({ipaddress.ip_address(a) for a in _METADATA_V4}
                                 | {ipaddress.ip_address("fd00:ec2::254")})
_LINK_LOCAL_V4: Final = ipaddress.IPv4Network("169.254.0.0/16")
_CGNAT: Final = ipaddress.IPv4Network("100.64.0.0/10")
_TRANSLATED: Final = ipaddress.IPv6Network("::ffff:0:0:0/96")
_NAT64: Final = ipaddress.IPv6Network("64:ff9b::/96")
_NAT64_LOCAL: Final = ipaddress.IPv6Network("64:ff9b:1::/48")
_COMPATIBLE: Final = ipaddress.IPv6Network("::/96")
# Special-use IPv6 blocks some Python releases report as global (fec0::/10 and 2001:20::/28 on all).
_SPECIAL_V6: Final = tuple(ipaddress.IPv6Network(n) for n in ("100::/64", "2001:2::/48", "2001:20::/28", "fec0::/10"))
# Blocks a `security.fake_ip_ranges` entry may never overlap: real internal hosts live there.
UNDECLARABLE: Final[tuple[Network, ...]] = tuple(ipaddress.ip_network(n) for n in (
    "0.0.0.0/32", "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "100.64.0.0/10", "::/128", "::1/128", "fc00::/7", "fe80::/10"))


def parse_ip(text: str) -> IP | None:
    try:
        return ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return None


def unwrap(ip: IP) -> IP:
    """The IPv4 address an IPv4-in-IPv6 wrapper delivers to; *ip* itself otherwise."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip in _TRANSLATED or ip in _NAT64:
            return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip


def _rfc6052(ip: ipaddress.IPv6Address, prefix: int) -> ipaddress.IPv4Address:
    value = int(ip)
    if prefix == 96:
        return ipaddress.IPv4Address(value & 0xFFFFFFFF)
    no_u_octet = (value >> 64) << 56 | (value & ((1 << 56) - 1))
    return ipaddress.IPv4Address((no_u_octet >> (88 - prefix)) & 0xFFFFFFFF)


def _floor_readings(ip: IP) -> list[IP]:
    ip = unwrap(ip)
    readings: list[IP] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.sixtofour is not None:
            readings.append(ip.sixtofour)
        if ip.teredo is not None:
            readings.extend(ip.teredo)
        if ip in _COMPATIBLE:
            readings.append(_rfc6052(ip, 96))
        if ip in _NAT64_LOCAL:
            readings.extend(_rfc6052(ip, n) for n in (48, 56, 64, 96))
    return readings


def _is_metadata(ip: IP) -> bool:
    return any(a in _METADATA_IPS or (isinstance(a, ipaddress.IPv4Address) and a in _LINK_LOCAL_V4)
               for a in _floor_readings(ip))


def _is_private(ip: IP) -> bool:
    ip = unwrap(ip)
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
            or ip.is_unspecified or (isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT)
            or (isinstance(ip, ipaddress.IPv6Address) and any(ip in n for n in _SPECIAL_V6)))


def classify(ip: IP) -> AddressClass:
    if _is_metadata(ip):
        return AddressClass.METADATA
    return AddressClass.PRIVATE if _is_private(ip) else AddressClass.PUBLIC


def in_declared(ip: IP, ranges: tuple[Network, ...]) -> bool:
    """*ip* is a local proxy's fake-ip sentinel: inside a declared block, by its embedded IPv4 or (for a
    NAT64 address whose embedded IPv4 is declarable) as itself."""
    embedded = unwrap(ip)
    readings: list[IP] = [embedded]
    if isinstance(ip, ipaddress.IPv6Address) and ip in _NAT64 and not any(embedded in n for n in UNDECLARABLE):
        readings.append(ip)
    return any(a in n for a in readings for n in ranges if a.version == n.version)
