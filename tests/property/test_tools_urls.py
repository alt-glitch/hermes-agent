"""TS18: every consumer that asks "private, internal or metadata?" of an address agrees with one
reference table: the SSRF guard (``is_safe_url``), its metadata floor (``is_always_blocked_url``),
browser hybrid routing (``url_is_private``) and the scheme-relative literal scan, across the IANA
special-purpose ranges, the IPv6 forms that carry an IPv4 target, and URL spellings of one host."""

import ipaddress

from hypothesis import example, given, settings
from hypothesis import strategies as st

from tools.browser_url_policy import literal_targets_metadata, url_is_private
from utils.url_safety import AddressClass, classify_address, is_always_blocked_url, is_safe_url

PUBLIC, BLOCKED, METADATA = "public", "blocked", "metadata"

# IANA IPv4/IPv6 Special-Purpose Address Registries ("globally reachable" decides public), plus the
# cloud metadata endpoints. Most specific entry wins; unlisted IPv4 and 2000::/3 are public.
_REFERENCE = [(ipaddress.ip_network(n), v) for n, v in [
    ("0.0.0.0/8", BLOCKED), ("10.0.0.0/8", BLOCKED), ("100.64.0.0/10", BLOCKED), ("127.0.0.0/8", BLOCKED),
    ("169.254.0.0/16", METADATA), ("172.16.0.0/12", BLOCKED), ("192.0.0.0/24", BLOCKED),
    ("192.0.0.9/32", PUBLIC), ("192.0.0.10/32", PUBLIC), ("192.0.0.170/31", BLOCKED), ("192.0.2.0/24", BLOCKED),
    ("192.31.196.0/24", PUBLIC), ("192.52.193.0/24", PUBLIC), ("192.88.99.0/24", PUBLIC),
    ("192.168.0.0/16", BLOCKED), ("192.175.48.0/24", PUBLIC), ("198.18.0.0/15", BLOCKED),
    ("198.51.100.0/24", BLOCKED), ("203.0.113.0/24", BLOCKED), ("224.0.0.0/4", BLOCKED), ("240.0.0.0/4", BLOCKED),
    ("255.255.255.255/32", BLOCKED), ("100.100.100.200/32", METADATA), ("1.1.1.0/24", PUBLIC),
    ("::/0", BLOCKED), ("2000::/3", PUBLIC), ("::1/128", BLOCKED), ("::/128", BLOCKED),
    ("64:ff9b:1::/48", BLOCKED), ("100::/64", BLOCKED), ("2001::/23", BLOCKED), ("2001::/32", BLOCKED),
    ("2001:1::1/128", PUBLIC), ("2001:1::2/128", PUBLIC), ("2001:2::/48", BLOCKED), ("2001:3::/32", PUBLIC),
    ("2001:4:112::/48", PUBLIC), ("2001:10::/28", BLOCKED), ("2001:20::/28", BLOCKED), ("2001:30::/28", PUBLIC),
    ("2001:db8::/32", BLOCKED), ("2002::/16", BLOCKED), ("2620:4f:8000::/48", PUBLIC), ("3fff::/20", BLOCKED),
    ("5f00::/16", BLOCKED), ("fc00::/7", BLOCKED), ("fd00:ec2::254/128", METADATA), ("fe80::/10", BLOCKED),
    ("fec0::/10", BLOCKED), ("ff00::/8", BLOCKED),
]]
_V4 = [net for net, _ in _REFERENCE if net.version == 4]


def _table(ip):
    hits = [(net.prefixlen, verdict) for net, verdict in _REFERENCE if net.version == ip.version and ip in net]
    return max(hits)[1] if hits else PUBLIC


def _v6(value):
    return ipaddress.IPv6Address(value)


# IPv6 forms that carry an IPv4 target. A transparent one (mapped, translated, NAT64 well-known) is its
# target; a relayed one (6to4, IPv4-compatible, local-use NAT64, Teredo) is metadata when a target it
# can carry is, else keeps its own (blocked) verdict.
_WRAPPERS = {
    "mapped": lambda v4: _v6((0xFFFF << 32) | v4),
    "translated": lambda v4: _v6((0xFFFF << 48) | v4),
    "nat64": lambda v4: _v6((0x64FF9B << 96) | v4),
    "6to4": lambda v4: _v6((0x2002 << 112) | (v4 << 80) | 1),
    "compatible": lambda v4: _v6(v4 if v4 > 1 else v4 | 0x01000000),
    "nat64-local": lambda v4: _v6((0x64FF9B0001 << 80) | v4),
    "teredo": lambda v4: _v6((0x20010000 << 96) | (v4 << 64) | 0xFFFF),
}
_TRANSPARENT = [ipaddress.ip_network(n) for n in ("::ffff:0:0/96", "::ffff:0:0:0/96", "64:ff9b::/96")]


def _relayed(ip):
    v4s = [ip.sixtofour] if ip.sixtofour else []
    v4s += list(ip.teredo or ())
    if ip in ipaddress.ip_network("::/96"):
        v4s.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    if ip in ipaddress.ip_network("64:ff9b:1::/48"):  # every RFC 6052 prefix length's reading
        v = int(ip)
        squeezed = (v >> 64) << 56 | (v & ((1 << 56) - 1))
        v4s += [ipaddress.IPv4Address((squeezed >> (88 - n)) & 0xFFFFFFFF) for n in (48, 56, 64)]
        v4s.append(ipaddress.IPv4Address(v & 0xFFFFFFFF))
    return v4s


def _reference(ip):
    if ip.version == 6 and any(ip in net for net in _TRANSPARENT):
        return _table(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    if ip.version == 6 and any(_table(v4) == METADATA for v4 in _relayed(ip)):
        return METADATA
    return _table(ip)


@st.composite
def _addresses(draw):
    net = draw(st.sampled_from([net for net, _ in _REFERENCE]))
    offset = draw(st.integers(0, net.num_addresses - 1))
    wrapper = draw(st.sampled_from([None, None, *_WRAPPERS]))
    if wrapper is None:
        return ipaddress.ip_address(int(net.network_address) + offset)
    v4net = draw(st.sampled_from(_V4))
    return _WRAPPERS[wrapper](int(v4net.network_address) + draw(st.integers(0, v4net.num_addresses - 1)))


def _host(ip, upper):
    text = str(ip).upper() if upper else str(ip)
    return f"[{text}]" if ip.version == 6 else text


# A trailing dot is a spelling of an IPv4 host only (``[::1].`` is not a URL).
_SPELLINGS = ["http://{h}/", "https://{h}:8443/a?b=1", "HTTP://{h}./x", "http://{h}#frag"]


@settings(max_examples=1500, deadline=None)
@given(_addresses(), st.sampled_from(_SPELLINGS), st.booleans())
@example(ipaddress.ip_address("::ffff:0:127.0.0.1"), "http://{h}/", False)
@example(ipaddress.ip_address("64:ff9b::7f00:1"), "http://{h}/", False)
@example(ipaddress.ip_address("224.0.0.1"), "http://{h}/", False)
@example(ipaddress.ip_address("fec0::1"), "http://{h}/", False)
@example(ipaddress.ip_address("5f00::1"), "http://{h}/", False)
def test_every_address_consumer_agrees_with_the_reference_table(ip, spelling, upper):
    expected = _reference(ip)
    cls = classify_address(ip)
    assert (cls is AddressClass.PUBLIC, cls is AddressClass.METADATA) == (expected == PUBLIC, expected == METADATA)
    host = _host(ip, upper)
    url = spelling.format(h=host) if ip.version == 4 else spelling.replace("{h}.", "{h}").format(h=host)
    assert is_safe_url(url) is (expected == PUBLIC)
    assert url_is_private(url) is (expected != PUBLIC)
    assert is_always_blocked_url(url) is (expected == METADATA)
    assert literal_targets_metadata(f"//{host}/x") is (expected == METADATA)
    # Userinfo makes the authority ambiguous: refused, but the floor still reads the host.
    assert is_safe_url(f"http://user@{host}/") is False
    assert is_always_blocked_url(f"http://user@{host}/") is (expected == METADATA)

