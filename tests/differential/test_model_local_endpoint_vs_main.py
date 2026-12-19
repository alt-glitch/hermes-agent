"""Which model endpoints are local servers, against `main`'s `is_local_endpoint` on the same generated URLs.

A local server gets the long read timeout (a reply may take minutes to begin on local hardware), no
paid-provider warning on an auxiliary pin, and counts as a local model in the daily snapshot. `main`'s fixes
widened the rule twice after users hit the short timeout: 8c3935ebe8 (Docker and Podman's names for the host,
`host.docker.internal`) and 6513138f26 (an Ollama box reached over Tailscale, 100.64.0.0/10). It also counts an
unqualified name (a Compose service such as `http://ollama:11434`) and an mDNS `.local` name. Every URL here is
one this build accepts as an endpoint; the verdict must be `main`'s.
"""

from baseline import requires_baseline, run_baseline
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.core.endpoint import Endpoint
from hermes.model.routing import RouteRequest, is_local, resolve

pytestmark = requires_baseline

_MAIN = """
import json, sys
from agent.model_metadata import is_local_endpoint
print(json.dumps([is_local_endpoint(url) for url in json.load(sys.stdin)]))
"""

_NAMES = ("ollama", "gpu-box", "localhost", "api.openai.com", "openrouter.ai", "host.docker.internal",
          "host.containers.internal", "host.lima.internal", "studio.local", "box.lan", "my.docker.internal.example",
          "localhost.example.com", "ollama.internal", "x")
_V4 = st.one_of(
    st.ip_addresses(v=4).map(str),
    st.sampled_from(("10.0.0.1", "172.16.0.1", "172.31.255.1", "172.32.0.1", "192.168.1.20", "100.64.0.1",
                     "100.127.255.254", "100.128.0.1", "100.63.255.255", "169.254.10.1", "127.0.0.1", "0.0.0.0",
                     "8.8.8.8", "1.1.1.1")))
_V6 = st.one_of(st.ip_addresses(v=6).map(lambda a: f"[{a}]"),
                st.sampled_from(("[::1]", "[fe80::1]", "[fd00::5]", "[2606:4700::1111]", "[::ffff:127.0.0.1]")))
_URL = st.builds(lambda scheme, host, port, path: f"{scheme}://{host}{port}{path}",
                 st.sampled_from(("http", "https")), st.one_of(st.sampled_from(_NAMES), _V4, _V6),
                 st.sampled_from(("", ":11434", ":8080", ":443")), st.sampled_from(("", "/v1", "/api/v1/")))


@given(urls=st.lists(_URL, min_size=40, max_size=40))
@settings(max_examples=5, deadline=None, derandomize=True, suppress_health_check=[HealthCheck.too_slow])
def test_a_local_server_is_mains(urls):
    theirs = run_baseline(_MAIN, urls)
    ours = [is_local(Endpoint.parse(url)) for url in urls]
    assert [(u, o) for u, o in zip(urls, ours, strict=True)] == [(u, t) for u, t in zip(urls, theirs, strict=True)]


def test_a_local_server_gets_the_long_read_timeout():
    """What the verdict decides at run time: a route to a Compose service or a Tailscale box waits as long
    for its first byte as one to localhost; a cloud provider's does not."""
    def read_timeout(url: str) -> float:
        request = RouteRequest(provider="custom", model="qwen3:8b", base_url=url, api_key="sk-test")
        return float(resolve(request, {}).timeouts.read)

    local = [read_timeout(u) for u in ("http://localhost:11434/v1", "http://ollama:11434/v1",
                                        "http://100.101.102.103:11434/v1", "http://host.docker.internal:11434/v1")]
    assert local == [1800.0] * 4
    assert read_timeout("https://api.example.com/v1") == 120.0
