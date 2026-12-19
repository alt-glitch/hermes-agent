"""One notion of "same endpoint" (URL-IDENTITY) and of "same provider" (PROVIDER-ALIAS)."""

import string
from dataclasses import dataclass, replace
from typing import Any

import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from hermes.core.endpoint import ALIASES, Endpoint, ProviderId
from hermes.model import Catalog

DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443}
schemes = st.sampled_from(sorted(DEFAULT_PORTS))
labels = st.text(string.ascii_lowercase + string.digits, min_size=1, max_size=6)
unicode_labels = st.text("abcüéñöçø中文яж", min_size=1, max_size=6).filter(lambda s: not s.isascii())
segments = st.one_of(
    st.text(string.ascii_letters + string.digits + "-_~!$&'()*+,;=:@", min_size=1, max_size=6),
    st.sampled_from(["%2F", "%20", "%C3%BC", "v1", "V1"]))
queries = st.text(string.ascii_letters + string.digits + "=&-_~/?", min_size=1, max_size=8)
paddings = st.sampled_from(["", " ", "\t", "\n  "])


def respell_case(text: str, flips: list[bool]) -> str:
    return "".join(c.upper() if flips[i % len(flips)] else c.lower() for i, c in enumerate(text))


@st.composite
def hosts(draw: st.DrawFn) -> tuple[str, str, bool]:
    """(canonical spelling, another spelling of the same host, may take a trailing dot)."""
    kind = draw(st.sampled_from(["dns", "idna", "ipv4", "ipv6"]))
    if kind == "dns":
        name = ".".join(draw(st.lists(labels, min_size=1, max_size=3)))
        return name, name, True
    if kind == "idna":
        label, tail = draw(unicode_labels), draw(labels)
        return f"{label.encode('idna').decode()}.{tail}", f"{label}.{tail}", True
    if kind == "ipv4":
        address = str(draw(st.ip_addresses(v=4)))
        return address, address, True
    ip = draw(st.ip_addresses(v=6))
    return f"[{ip.compressed}]", f"[{ip.exploded}]", False


@dataclass(frozen=True)
class Url:
    """The parts of a URL in canonical spelling, plus another spelling of its host."""

    scheme: str
    host: str
    port: int | None  # None: the scheme default, unwritten
    path: tuple[str, ...]
    query: str
    alt_host: str = ""
    dot_ok: bool = False

    @property
    def text(self) -> str:
        port = "" if self.port is None else f":{self.port}"
        query = f"?{self.query}" if self.query else ""
        return f"{self.scheme}://{self.host}{port}{''.join('/' + s for s in self.path)}{query}"


@st.composite
def urls(draw: st.DrawFn) -> Url:
    scheme, (host, alt_host, dot_ok) = draw(schemes), draw(hosts())
    port = draw(st.one_of(st.none(), st.integers(1, 65535).filter(lambda p: p != DEFAULT_PORTS[scheme])))
    path = tuple(draw(st.lists(segments, max_size=3)))
    return Url(scheme, host, port, path, draw(st.one_of(st.just(""), queries)), alt_host, dot_ok)


def respell_segment(segment: str, where: int, lower_hex: bool) -> str:
    """Percent-encode one unreserved character, or lowercase the hex of an existing escape."""
    if "%" in segment:
        return segment.lower() if lower_hex else segment
    char = segment[where % len(segment)]
    if char not in string.ascii_letters + string.digits + "-._~":
        return segment
    return segment.replace(char, f"%{ord(char):02x}" if lower_hex else f"%{ord(char):02X}", 1)


@st.composite
def equivalent_spellings(draw: st.DrawFn) -> tuple[str, str]:
    """A canonical URL and another spelling of it: case, default port, IDNA, trailing dot,
    escapes, dot segments, trailing slashes, empty query, fragment, userinfo, whitespace."""
    url = draw(urls())
    scheme, port, query = url.scheme, url.port, url.query
    flips = draw(st.lists(st.booleans(), min_size=1, max_size=8))
    host = respell_case(draw(st.sampled_from([url.host, url.alt_host])), flips)
    host += draw(st.sampled_from(["", "."])) if url.dot_ok else ""
    port_text = f":{port}" if port is not None else draw(st.sampled_from(["", f":{DEFAULT_PORTS[scheme]}", ":"]))
    path = [respell_segment(s, draw(st.integers(0, 5)), draw(st.booleans())) for s in url.path]
    cut = draw(st.integers(0, len(path)))
    path[cut:cut] = draw(st.sampled_from([[], ["."], ["junk", ".."], ["%2e"]]))
    path_text = "".join("/" + s for s in path) + draw(st.sampled_from(["", "/", "//"]))
    query_text = f"?{query}" if query else draw(st.sampled_from(["", "?"]))
    tail = draw(st.sampled_from(["", "#", "#section"]))
    userinfo, pad = draw(st.sampled_from(["", "user@", "user:pw@"])), draw(paddings)
    variant = f"{pad}{respell_case(scheme, flips)}://{userinfo}{host}{port_text}{path_text}{query_text}{tail}{pad}"
    return url.text, variant


@settings(max_examples=500)
@given(equivalent_spellings())
@example(("https://api.example.com/v1", "https://API.Example.com/v1"))  # pool, metadata, agent_init: DIFF
@example(("https://api.example.com/v1", "https://api.example.com:443/v1"))  # only route_identity: same
@example(("https://lab.example.com/v1", "https://LAB.example.com/v1/"))  # left its own credential pool
@example(("https://api.example.com/v1", "https://api.example.com/v1?"))
@example(("https://api.example.com/v1", "https://api.example.com/v1#"))
@example(("https://api.example.com/v1", "https://api.example.com./v1"))
@example(("https://api.example.com/v1", "  https://api.example.com/v1  "))
@example(("https://xn--bcher-kva.example/v1", "https://bücher.example/v1"))
@example(("https://api.example.com/v1?a=1", "https://api.example.com/v1/?a=1"))
def test_equivalent_spellings_parse_to_one_endpoint(pair: tuple[str, str]) -> None:
    canonical, variant = pair
    expected, got = Endpoint.parse(canonical), Endpoint.parse(variant)
    assert got == expected and hash(got) == hash(expected)
    assert str(got) == got.url == canonical
    assert Endpoint.parse(str(got)) == got


OTHER_SCHEME = {"http": "https", "https": "http", "ws": "wss", "wss": "ws"}


@st.composite
def different_endpoints(draw: st.DrawFn) -> tuple[str, str, bool]:
    """Two URLs that name different endpoints, and whether their origins differ too."""
    url = draw(urls())
    kind = draw(st.sampled_from(["scheme", "port", "host", "path_case", "inner_slash", "query"]))
    if kind == "scheme":
        return url.text, replace(url, scheme=OTHER_SCHEME[url.scheme]).text, True
    if kind == "port":
        effective = DEFAULT_PORTS[url.scheme] if url.port is None else url.port
        return url.text, replace(url, port=effective % 65535 + 1).text, True
    if kind == "host":
        return url.text, replace(url, host=f"{draw(labels)}.other.test").text, True
    if kind == "path_case":
        segment = draw(st.text(string.ascii_letters, min_size=1, max_size=4))
        assume(segment.swapcase() != segment)
        return (replace(url, path=(*url.path, segment)).text,
                replace(url, path=(*url.path, segment.swapcase())).text, False)
    if kind == "inner_slash":
        return replace(url, path=("v1",)).text, replace(url, path=("", "v1")).text, False
    return url.text, replace(url, query=url.query + "x").text, False


@settings(max_examples=500)
@given(different_endpoints())
@example(("https://api.example.com/v1", "https://api.example.com/V1", False))  # main, switch, runtime: same
@example(("http://api.example.com/v1", "https://api.example.com/v1", True))
@example(("https://api.example.com/v1", "https://api.example.com:8443/v1", True))
@example(("https://api.example.com/v1", "https://api.example.org/v1", True))
@example(("https://r.openai.azure.com/openai?api-version=1", "https://r.openai.azure.com/openai?api-version=2", False))
def test_different_endpoints_stay_different(case: tuple[str, str, bool]) -> None:
    a_text, b_text, origins_differ = case
    a, b = Endpoint.parse(a_text), Endpoint.parse(b_text)
    assert a != b and a.url != b.url
    assert (a.origin != b.origin) == origins_differ


url_alphabet = string.ascii_letters + string.digits + "-._~:/?#[]@!$&'()*+,;=% \\ü中\t"


@settings(max_examples=1000)
@given(st.one_of(
    st.text(),
    st.builds("{}://{}".format, st.sampled_from(["http", "HTTPS", "ws", "wss", "ftp", "file", ""]),
              st.text(url_alphabet, max_size=40))))
@example("http://[::1]:11434/v1")  # config_secret_refs rendered it as http://::1:11434/v1
@example("https://api.example.com/v1//")  # route_identity needed two passes to settle
@example("ftp://files.example.com/")
@example("https://h/%2e%2e/a/%2E/b")
@example("https://u:p@ss@h:443/a?#")
def test_any_text_is_an_endpoint_or_a_value_error(text: str) -> None:
    try:
        endpoint = Endpoint.parse(text)
    except ValueError:
        return
    again = Endpoint.parse(endpoint.url)
    assert again == endpoint and again.url == endpoint.url
    assert Endpoint.parse(endpoint.request_url).userinfo == endpoint.userinfo


@settings(max_examples=300)
@given(urls(), st.text(string.ascii_letters + string.digits + "-._~!$&'()*+,;=", min_size=1, max_size=10),
       st.booleans())
@example(Url("https", "api.example.com", None, ("v1",), ""), "hunter2", True)
def test_userinfo_is_kept_but_never_identity(url: Url, secret: str, with_user: bool) -> None:
    userinfo = f"user:pw-{secret}" if with_user else f"pw-{secret}"
    with_creds = Endpoint.parse(replace(url, host=f"{userinfo}@{url.host}").text)
    plain = Endpoint.parse(url.text)
    assert with_creds == plain and hash(with_creds) == hash(plain)
    assert f"pw-{secret}" not in with_creds.url + str(with_creds) + repr(with_creds)
    scheme = url.scheme
    assert with_creds.request_url == plain.url.replace(f"{scheme}://", f"{scheme}://{userinfo}@", 1)
    assert Endpoint.parse(with_creds.request_url).userinfo == userinfo


LOOPBACK = {"localhost": "localhost", "LOCALHOST": "localhost", "localhost.": "localhost",
            "127.0.0.1": "127.0.0.1", "127.1.2.3": "127.1.2.3", "[::1]": "::1",
            "[0:0:0:0:0:0:0:1]": "::1", "[::ffff:127.0.0.1]": "::ffff:127.0.0.1"}
loopbacks = st.sampled_from(sorted(LOOPBACK))


@settings(max_examples=300)
@given(schemes, st.one_of(st.just(""), st.integers(1, 65535).map(":{}".format)), loopbacks, loopbacks,
       st.lists(segments, max_size=2))
@example("http", ":11434", "localhost", "127.0.0.1", ["v1"])  # the cron credential guard
@example("http", ":11434", "127.0.0.1", "[::1]", ["v1"])
def test_loopback_names_share_an_origin_not_an_identity(scheme: str, port: str, one: str, two: str,
                                                        path: list[str]) -> None:
    tail = "".join("/" + s for s in path)
    a, b = Endpoint.parse(f"{scheme}://{one}{port}{tail}"), Endpoint.parse(f"{scheme}://{two}{port}{tail}")
    assert a.is_loopback and b.is_loopback
    assert a.origin == b.origin  # a loopback credential never leaves the machine
    assert (a == b) == (LOOPBACK[one] == LOOPBACK[two])  # but each name is its own socket
    assert Endpoint.parse(f"{OTHER_SCHEME[scheme]}://{two}{port}{tail}").origin != a.origin
    other_port = (a.port % 65535) + 1
    assert Endpoint.parse(f"{scheme}://{two}:{other_port}{tail}").origin != a.origin
    bind_all = Endpoint.parse(f"{scheme}://0.0.0.0{port}{tail}")
    assert not bind_all.is_loopback and bind_all.origin != a.origin


KNOWN = sorted(ALIASES.entries)
CANONICAL = frozenset(ALIASES.entries.values())
provider_names = st.one_of(st.sampled_from(KNOWN),
                           st.text(string.ascii_letters + string.digits + "-_. ", min_size=1, max_size=12))
case_flips = st.lists(st.booleans(), min_size=1, max_size=12)


def spelled(name: str, flips: list[bool], pad: str) -> str:
    return pad + respell_case(name, flips) + pad


@settings(max_examples=1000)
@given(provider_names, case_flips, paddings)
@example("Claude", [False], "")  # image routing: 'Claude' -> 'claude' but 'claude' -> 'anthropic'
@example("qwen", [False], "")
@example("google", [False], "")
@example("opencode", [False], "")
@example("kimi", [False], "")
def test_a_provider_spelling_has_one_canonical_id(name: str, flips: list[bool], pad: str) -> None:
    assume(name.strip())
    pid = ProviderId.parse(spelled(name, flips, pad))
    assert pid == ProviderId.parse(name) == ProviderId.parse(name.upper()) == ProviderId.parse(name.lower())
    assert ProviderId.parse(str(pid)) == pid
    assert ALIASES.entries.get(pid.name, pid.name) == pid.name  # an id is never itself an alias
    folded = name.strip().lower()
    assert pid.name in CANONICAL if folded in ALIASES.entries else pid.name == folded


DECIDED = {"qwen": "qwen-oauth", "google": "gemini", "opencode": "opencode-zen", "zen": "opencode-zen",
           "kimi": "kimi-coding", "moonshot": "kimi-coding", "claude": "anthropic",
           "open-router": "openrouter", "openai": "openai"}


@pytest.fixture(scope="module")
def with_google(tmp_path_factory: pytest.TempPathFactory) -> Catalog:
    """The provider table of a profile with the google port enabled: `gemini` and its spellings left core with
    main's google plugin (main's _PROVIDER_ALIASES still keyed `google` as `gemini`), so the port names them."""
    from hermes.core.home import Home
    from hermes.plugins import Plugins
    from hermes.plugins.providers import catalog

    root = tmp_path_factory.mktemp("home")
    (root / "config.yaml").write_text("plugins:\n  enabled: [google]\n")
    return catalog(Plugins.open(Home.at(root), {}))[0]


@given(st.sampled_from(sorted(DECIDED)), case_flips, paddings)
@example("qwen", [False], "")  # models, providers, fallback: 'alibaba', another credential
@example("google", [False], "")
@example("opencode", [False], "")
@example("kimi", [False], "")
@example("claude", [True], "")
def test_disputed_spellings_follow_the_credential_path(with_google: Catalog, name: str, flips: list[bool],
                                                       pad: str) -> None:
    assert with_google.canonical(ProviderId.parse(spelled(name, flips, pad)).name) == DECIDED[name]


@settings(max_examples=500)
@given(st.one_of(st.text(), st.integers(-10**12, 10**12), st.booleans(), st.none(), st.floats(),
                 st.lists(st.text(max_size=3), max_size=2)))
@example(2070)  # an unquoted YAML provider name
@example(True)
@example("ß")
def test_any_value_is_a_provider_id_or_a_value_error(value: Any) -> None:
    yaml_integer = isinstance(value, int) and not isinstance(value, bool)
    name_like = yaml_integer or (isinstance(value, str) and value.strip())
    if not name_like:
        with pytest.raises(ValueError):
            ProviderId.parse(value)
        return
    pid = ProviderId.parse(value)
    assert ProviderId.parse(str(pid)) == pid
    assert ProviderId.parse(str(value)) == pid


def fold(name: str) -> str:
    return name.strip().casefold()


@settings(max_examples=500)
@given(st.dictionaries(provider_names.filter(str.strip), provider_names.filter(str.strip), max_size=6))
@example({"claude": "my-claude"})  # a plugin may not take a built-in spelling
@example({"bar": "claude", "baz": "bar"})  # an alias aimed at an alias lands on its id
@example({"anthropic": "elsewhere", "x": "anthropic"})
def test_plugin_aliases_extend_without_changing_existing_names(extra: dict[str, str]) -> None:
    table = ALIASES.with_aliases(extra)
    assert all(table.entries[canonical] == canonical for canonical in table.entries.values())
    assert all(table.entries[spelling] == pid for spelling, pid in ALIASES.entries.items())
    seen = set(ALIASES.entries)
    for alias, target in extra.items():
        seen.add(fold(target))
        if fold(alias) not in seen:
            assert ProviderId.parse(alias, table) == ProviderId.parse(target, table)
        seen.add(fold(alias))
        assert ProviderId.parse(str(ProviderId.parse(alias, table)), table) == ProviderId.parse(alias, table)
