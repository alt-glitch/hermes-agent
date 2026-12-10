"""URL-IDENTITY / CRED-ENDPOINT-BINDING: one notion of "same endpoint".

Every spelling of one base URL (host case, default port, trailing slash, empty query or
fragment, trailing dot on the host) parses to the same ``Endpoint``; different hosts, ports,
schemes or path case never do; parsing is idempotent through the canonical spelling.
"""

from hypothesis import example, given, strategies as st

from providers.endpoint import Endpoint, same_endpoint

labels = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=8)
hosts = st.lists(labels, min_size=2, max_size=4).map(".".join)
paths = st.lists(st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.", min_size=1, max_size=6)
                 .filter(lambda s: s not in {".", ".."}), max_size=3).map(lambda xs: "".join("/" + x for x in xs))
schemes = st.sampled_from(["http", "https"])
ports = st.one_of(st.none(), st.integers(min_value=1, max_value=65535))


def _spell(scheme: str, host: str, port: int | None, path: str, draw) -> str:
    """A random equivalent spelling of the endpoint."""
    host = "".join(c.upper() if draw(st.booleans()) else c for c in host)
    if draw(st.booleans()):
        host += "."
    default = {"http": 80, "https": 443}[scheme]
    if port is None and draw(st.booleans()):
        port_part = f":{default}"
    else:
        port_part = f":{port}" if port is not None else ""
    scheme_text = scheme.upper() if draw(st.booleans()) else scheme
    tail = draw(st.sampled_from(["", "/", "?", "#", "/?", "/#"]))
    return f"{scheme_text}://{host}{port_part}{path}{tail}"


@given(schemes, hosts, ports, paths, st.data())
@example("https", "lab.example.com", None, "/v1", None)
def test_equivalent_spellings_are_one_endpoint(scheme, host, port, path, data):
    draw = data.draw if data is not None else (lambda s: True)
    base = f"{scheme}://{host}" + (f":{port}" if port is not None else "") + path
    spelled = _spell(scheme, host, port, path, draw) if data is not None else "https://LAB.example.com/v1/"
    a, b = Endpoint.parse(base), Endpoint.parse(spelled)
    assert a is not None and a == b
    assert Endpoint.parse(a.url) == a
    assert same_endpoint(base, spelled)


@given(schemes, hosts, ports, paths, hosts)
def test_different_hosts_differ(scheme, host, port, path, other):
    if other.lower() == host.lower():
        return
    a = Endpoint.parse(f"{scheme}://{host}{path}")
    b = Endpoint.parse(f"{scheme}://{other}{path}")
    assert a != b and a.origin != b.origin


@given(hosts, paths)
def test_scheme_and_path_case_are_identity(host, path):
    assert Endpoint.parse(f"http://{host}{path}") != Endpoint.parse(f"https://{host}{path}")
    if path.lower() != path:
        assert Endpoint.parse(f"https://{host}{path}") != Endpoint.parse(f"https://{host}{path.lower()}")


@given(st.text(max_size=30))
def test_parse_is_total(text):
    parsed = Endpoint.parse(text)
    assert parsed is None or Endpoint.parse(parsed.url) == parsed


MANDATED = ["https://api.openai.com/v1", "https://eu.api.openai.com/v1", "https://api.anthropic.com", "https://api.x.ai/v1",
            "https://api.meta.ai/v1", "https://api.router.com/v1", "https://api.actual.inc/v1", "https://api.kimi.com/coding/v1",
            "https://bedrock-runtime.us-east-1.amazonaws.com", "https://api.minimax.io/anthropic"]


@given(st.sampled_from(MANDATED), st.data())
def test_host_api_mode_follows_endpoint_identity(url, data):
    """The mandated wire protocol depends on the endpoint, not its spelling, and a lookalike host
    or a path that merely contains the real host gets nothing from the table."""
    from providers.table import host_api_mode

    endpoint = Endpoint.parse(url)
    spelled = _spell(endpoint.scheme, endpoint.host, endpoint.port, endpoint.path, data.draw)
    assert host_api_mode(spelled) == host_api_mode(url) is not None
    assert host_api_mode(f"{endpoint.scheme}://{endpoint.host}.attacker.test/v1") is None
    assert host_api_mode(f"https://proxy.test/{endpoint.host}/v1") is None
