"""CRED-ENDPOINT-BINDING: a custom endpoint's credential pool is found by any spelling of its URL.

The original code matched custom endpoints by the raw string minus a trailing slash, so a pool
configured under ``https://LAB.example.com/v1`` was missing for a runtime on ``https://lab.example.com/v1``
and the request went out with no key. Pools are now keyed by the canonical ``Endpoint`` spelling.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings, strategies as st

CONFIGURED = "https://LAB.example.com/v1"
KEY = "sk-lab-0123456789abcdef0123"


def _setup() -> None:
    home = Path(os.environ["HERMES_HOME"])
    (home / "config.yaml").write_text(f"providers:\n  lab:\n    name: Lab\n    base_url: {CONFIGURED}\n")
    row = {"id": "l1", "label": "lab", "auth_type": "api_key", "priority": 0, "source": "manual",
           "access_token": KEY, "base_url": CONFIGURED}
    (home / "auth.json").write_text(json.dumps({"version": 1, "providers": {}, "credential_pool": {"lab": [row]}}))


spellings = st.builds(
    lambda host, port, slash: f"https://{host}{port}/v1{slash}",
    st.sampled_from(["lab.example.com", "LAB.example.com", "Lab.Example.COM", "lab.example.com."]),
    st.sampled_from(["", ":443"]),
    st.sampled_from(["", "/"]),
)


@settings(max_examples=16, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(url=spellings)
@example(url="https://lab.example.com/v1")
def test_any_spelling_of_the_configured_url_finds_its_pool(url):
    from agent.credential_pool import get_custom_provider_pool_key
    from agent.custom_entry_pool import load_runtime_pool

    _setup()
    assert get_custom_provider_pool_key(url) == "lab"
    pool = load_runtime_pool("custom", url)
    assert pool is not None and [e.runtime_api_key for e in pool.entries()] == [KEY]


def test_another_host_does_not_get_the_key():
    from agent.credential_pool import get_custom_provider_pool_key
    from agent.custom_entry_pool import load_runtime_pool

    _setup()
    assert get_custom_provider_pool_key("https://lab.example.org/v1") is None
    pool = load_runtime_pool("custom", "https://lab.example.org/v1")
    assert pool is None or KEY not in [e.runtime_api_key for e in pool.entries()]
