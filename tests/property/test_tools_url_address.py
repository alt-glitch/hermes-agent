"""TS18 (one private-address classifier): every URL consumer the tools have (the SSRF verdict on a
URL, the connect-time dial check, the metadata floor, the bare classifier) agrees with one reference
table of where an address delivers, for every IANA special-purpose block and every IPv6 wrapper that
delivers to an embedded IPv4 address, in every URL spelling a model may write.

The reference table is written here, from the IANA registries and RFC 6052/3056/4380/4291, not read
from the code under test. `main`'s browser router disagreed with its SSRF guard on the
counterexamples below (`::ffff:0:127.0.0.1`, `64:ff9b::7f00:1`, `224.0.0.1`, `fec0::1`, `5f00::1`
routed as public); broken variant evidence: `_refs/tmp/tools3/media/broken/ts18.txt`.
"""
from __future__ import annotations

import ipaddress
import socket
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.tools.net import AddressClass, Blocked, Refusal, UrlPolicy, classify

V4_PRIVATE = [ipaddress.IPv4Network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
    "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4",
    "240.0.0.0/4", "255.255.255.255/32")]
V4_METADATA = [ipaddress.IPv4Network("169.254.0.0/16"), ipaddress.IPv4Network("100.100.100.200/32")]
V6_PRIVATE = [ipaddress.IPv6Network(n) for n in (
    "::/128", "::1/128", "100::/64", "2001:2::/48", "2001:20::/28", "2001:db8::/32", "2002::/16", "fc00::/7",
    "fe80::/10", "fec0::/10", "ff00::/8", "5f00::/16", "3fff::/20", "::/96")]
METADATA_V6 = ipaddress.IPv6Address("fd00:ec2::254")
MAPPED = ipaddress.IPv6Network("::ffff:0:0/96")
TRANSLATED = ipaddress.IPv6Network("::ffff:0:0:0/96")
NAT64 = ipaddress.IPv6Network("64:ff9b::/96")


def reference(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> AddressClass:
    """Where *ip* delivers, judged by the IPv4 address it carries when it is a wrapper."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip == METADATA_V6:
            return AddressClass.METADATA
        if ip in MAPPED or ip in TRANSLATED or ip in NAT64:
            return reference(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        carried = [a for a in (ip.sixtofour, *(ip.teredo or ())) if a is not None]
        if ip in ipaddress.IPv6Network("::/96") and int(ip) > 1:
            carried.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
        if any(reference(a) is AddressClass.METADATA for a in carried):
            return AddressClass.METADATA
        unroutable = ip.is_reserved or ip.is_multicast or not ip.is_global  # IETF-reserved space (::/8 ...)
        return AddressClass.PRIVATE if any(ip in n for n in V6_PRIVATE) or unroutable else AddressClass.PUBLIC
    if any(ip in n for n in V4_METADATA) or str(ip) in ("169.254.169.254", "169.254.170.2", "169.254.169.253"):
        return AddressClass.METADATA
    if str(ip) in ("192.0.0.9", "192.0.0.10"):  # PCP and TURN anycast: globally reachable per IANA
        return AddressClass.PUBLIC
    return AddressClass.PRIVATE if any(ip in n for n in V4_PRIVATE) or not ip.is_global else AddressClass.PUBLIC


def _in(net: ipaddress.IPv4Network | ipaddress.IPv6Network) -> st.SearchStrategy[Any]:
    return st.integers(0, net.num_addresses - 1).map(lambda i: net[i])


v4 = st.one_of(st.builds(ipaddress.IPv4Address, st.integers(0, 2**32 - 1)), *[_in(n) for n in V4_PRIVATE + V4_METADATA])
v6_raw = st.one_of(st.builds(ipaddress.IPv6Address, st.integers(0, 2**128 - 1)), *[_in(n) for n in V6_PRIVATE])
wrapped = st.one_of(
    v4.map(lambda a: ipaddress.IPv6Address(int(MAPPED.network_address) | int(a))),
    v4.map(lambda a: ipaddress.IPv6Address(int(TRANSLATED.network_address) | int(a))),
    v4.map(lambda a: ipaddress.IPv6Address(int(NAT64.network_address) | int(a))),
    v4.map(lambda a: ipaddress.IPv6Address((0x2002 << 112) | (int(a) << 80))),
)
addresses = st.one_of(v4, v6_raw, wrapped)


def _resolver(ip: str) -> Any:
    def resolve(host: str, port: int | None) -> list[tuple[Any, ...]]:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (ip, port or 0))]
    return resolve


def _spellings(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> list[str]:
    if isinstance(ip, ipaddress.IPv6Address):
        return [f"http://[{ip}]/", f"https://[{ip.exploded}]:8443/x", f"http://[{str(ip).upper()}]/?q=1"]
    return [f"http://{ip}/", f"https://{ip}:443/a#f", f"http://{ip}./"]


@settings(max_examples=600, deadline=None)
@given(addresses)
@example(ipaddress.ip_address("::ffff:0:127.0.0.1"))
@example(ipaddress.ip_address("64:ff9b::7f00:1"))
@example(ipaddress.ip_address("224.0.0.1"))
@example(ipaddress.ip_address("fec0::1"))
@example(ipaddress.ip_address("5f00::1"))
@example(ipaddress.ip_address("64:ff9b::a9fe:a9fe"))
@example(ipaddress.ip_address("2002:a9fe:a9fe::1"))
def test_every_consumer_agrees_with_the_reference(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    want = reference(ip)
    assert classify(ip) is want
    policy = UrlPolicy(resolve=_resolver(str(ip)))
    expected = {AddressClass.PUBLIC: None, AddressClass.PRIVATE: Refusal.PRIVATE,
                AddressClass.METADATA: Refusal.METADATA}
    for url in _spellings(ip):
        assert policy.refusal(url) is expected[want], url
        assert policy.floor_blocked(url) is (want is AddressClass.METADATA), url
    by_name = UrlPolicy(resolve=_resolver(str(ip)))
    assert by_name.refusal("https://some.example/") is expected[want]
    try:
        by_name.dial("some.example", 443, "https")
        dialled = None
    except Blocked as error:
        dialled = error.refusal
    assert dialled is expected[want]
    # allow_private opens ordinary private space, never the metadata floor
    opened = UrlPolicy(allow_private=True, resolve=_resolver(str(ip)))
    assert opened.refusal("https://some.example/") is (Refusal.METADATA if want is AddressClass.METADATA else None)
